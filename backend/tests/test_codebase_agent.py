import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db.database import db_session, init_db, utc_now_iso
from app.indexer.ast_extractor import TreeSitterASTExtractor
from app.indexer.index_builder import CodebaseIndexBuilder
from app.main import app
from app.agent.orchestrator import CodebaseUnderstandingOrchestrator
from app.tools.code_tools import CodebaseToolkit


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Creates an isolated SQLite DB, FAISS vector dir, and cloned copy of sample_target_app."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "vectors").mkdir(exist_ok=True)
    (data_dir / "repos").mkdir(exist_ok=True)

    target_repo_copy = tmp_path / "shopflow_repo"
    shutil.copytree(settings.sample_app_dir, target_repo_copy)

    monkeypatch.setattr(settings, "data_dir", data_dir)
    init_db(settings.sqlite_path)

    project_id = "proj_test_shopflow"
    with db_session(settings.sqlite_path) as conn:
        conn.execute(
            """
            INSERT INTO projects (id, name, source_type, root_path, index_status, updated_at)
            VALUES (?, ?, 'local', ?, 'pending', ?)
            """,
            (project_id, "ShopFlow Test Repo", str(target_repo_copy), utc_now_iso()),
        )

    builder = CodebaseIndexBuilder(db_path=settings.sqlite_path, vectors_dir=settings.vectors_dir)
    index_res = builder.index_project(project_id)
    return {
        "project_id": project_id,
        "repo_path": target_repo_copy,
        "db_path": settings.sqlite_path,
        "vectors_dir": settings.vectors_dir,
        "index_res": index_res,
    }


def test_1_file_search_and_layer_classification(isolated_env):
    tk = CodebaseToolkit(
        isolated_env["project_id"],
        db_path=isolated_env["db_path"],
        vectors_dir=isolated_env["vectors_dir"],
    )
    fe_res = tk.file_search("LoginForm", layer_filter="frontend")
    assert any("LoginForm.tsx" in r["relative_path"] for r in fe_res["results"])

    db_res = tk.file_search("users __tablename__", layer_filter="database")
    assert any("user_model.py" in r["relative_path"] for r in db_res["results"])


def test_2_symbol_extraction_and_search(isolated_env):
    tk = CodebaseToolkit(
        isolated_env["project_id"],
        db_path=isolated_env["db_path"],
        vectors_dir=isolated_env["vectors_dir"],
    )
    # React TSX Component
    comp = tk.symbol_search("LoginForm", symbol_kinds=["component"])["results"]
    assert len(comp) >= 1
    assert comp[0]["relative_path"] == "frontend/src/components/auth/LoginForm.tsx"
    assert comp[0]["start_line"] >= 1

    # Backend Business Service Method
    svc = tk.symbol_search("authenticate_user", layer_filter="backend")["results"]
    assert any(s["qualified_name"] == "AuthService.authenticate_user" for s in svc)

    # SQLAlchemy Database Model
    mdl = tk.symbol_search("OrderModel", symbol_kinds=["model"])["results"]
    assert any(s["name"] == "OrderModel" and "[Table: orders]" in s["docstring"] for s in mdl)

    # Express TypeScript Route AST support check
    extractor = TreeSitterASTExtractor()
    express_ast = extractor.extract(
        'import express from "express";\nconst router = express.Router();\nrouter.post("/api/payments/:id", handlePayment);\n',
        "typescript",
    )
    assert len(express_ast.endpoints) == 1
    assert express_ast.endpoints[0].direction == "EXPOSED_BACKEND"
    assert express_ast.endpoints[0].normalized_path == "/api/payments/:param"


def test_3_cross_layer_api_bridge(isolated_env):
    tk = CodebaseToolkit(
        isolated_env["project_id"],
        db_path=isolated_env["db_path"],
        vectors_dir=isolated_env["vectors_dir"],
    )
    bridge = tk.dependency_analyzer("/api/orders", direction="api_bridge")
    http_bridges = bridge["http_bridges"]
    assert len(http_bridges) >= 2
    pairs = {(b["from_symbol"], b["to_symbol"]) for b in http_bridges}
    assert ("submitOrder", "create_order_endpoint") in pairs
    assert ("fetchUserOrders", "list_orders_endpoint") in pairs


def test_4_end_to_end_frontend_backend_database_tracing(isolated_env):
    orchestrator = CodebaseUnderstandingOrchestrator(
        isolated_env["project_id"],
        db_path=isolated_env["db_path"],
        vectors_dir=isolated_env["vectors_dir"],
    )
    # Use Case 1: Login execution flow
    resp = orchestrator.run_query("Luồng đăng nhập của hệ thống đang hoạt động như thế nào?")
    assert resp.intent == "FLOW_TRACE"
    assert len(resp.tool_calls) >= 5
    assert resp.execution_flow is not None

    layers_covered = {n.layer for n in resp.execution_flow.nodes}
    assert {"frontend", "backend", "database"}.issubset(layers_covered)

    symbols_covered = {n.symbol_name for n in resp.execution_flow.nodes}
    assert "LoginForm" in symbols_covered
    assert "loginUser" in symbols_covered
    assert "login_endpoint" in symbols_covered
    assert "AuthController.login" in symbols_covered
    assert "AuthService.authenticate_user" in symbols_covered
    assert "UserModel" in symbols_covered

    # Use Case 3: User profile data trace
    resp_uc3 = orchestrator.run_query(
        "Dữ liệu thông tin người dùng được lấy từ Database và hiển thị trên giao diện như thế nào?"
    )
    uc3_symbols = {n.symbol_name for n in resp_uc3.execution_flow.nodes}
    assert "UserProfileCard" in uc3_symbols
    assert "getUserProfile" in uc3_symbols
    assert "UserService.get_user_profile" in uc3_symbols
    assert "UserModel" in uc3_symbols


def test_5_change_impact_analysis_and_modification_locator(isolated_env):
    orchestrator = CodebaseUnderstandingOrchestrator(
        isolated_env["project_id"],
        db_path=isolated_env["db_path"],
        vectors_dir=isolated_env["vectors_dir"],
    )
    # Use Case 2: Lock account after 5 failed login attempts
    uc2 = orchestrator.run_query(
        "Tôi muốn bổ sung chức năng khóa tài khoản sau 5 lần đăng nhập sai. Tôi cần chỉnh sửa những file nào?"
    )
    assert uc2.intent == "FEATURE_MODIFICATION"
    assert uc2.change_impact is not None
    must_change_paths = {
        it.file_path for it in uc2.change_impact.items if it.category == "MUST CHANGE"
    }
    assert "backend/src/services/auth_service.py" in must_change_paths
    assert "backend/src/models/user_model.py" in must_change_paths
    assert "backend/src/repositories/user_repository.py" in must_change_paths

    should_check_paths = {
        it.file_path for it in uc2.change_impact.items if it.category == "SHOULD CHECK"
    }
    assert "frontend/src/components/auth/LoginForm.tsx" in should_check_paths

    # Use Case 4: Impact of modifying UserService
    uc4 = orchestrator.run_query("Nếu thay đổi UserService thì những module nào có thể bị ảnh hưởng?")
    assert uc4.intent == "IMPACT_ANALYSIS"
    assert uc4.change_impact is not None
    impacted_paths = {it.file_path for it in uc4.change_impact.items}
    assert "backend/src/services/user_service.py" in impacted_paths
    assert "backend/src/controllers/user_controller.py" in impacted_paths
    assert "backend/src/services/order_service.py" in impacted_paths
    assert any("test_order_service.py" in t for t in uc4.change_impact.recommended_tests)


def test_6_mermaid_validity_and_anti_hallucination(isolated_env):
    orchestrator = CodebaseUnderstandingOrchestrator(
        isolated_env["project_id"],
        db_path=isolated_env["db_path"],
        vectors_dir=isolated_env["vectors_dir"],
    )
    order_resp = orchestrator.run_query("Tôi muốn tìm hiểu luồng tạo đơn hàng trong hệ thống.")
    mermaid = order_resp.execution_flow.mermaid_code
    assert mermaid.startswith("sequenceDiagram")
    assert "participant N1 as" in mermaid
    assert "->>" in mermaid

    # Anti-hallucination: Ask about non-existent blockchain mining feature
    alien_resp = orchestrator.run_query("Luồng đào Bitcoin bằng ví Web3 hoạt động như thế nào?")
    assert len(alien_resp.execution_flow.nodes) == 0
    assert len(alien_resp.citations) == 0
    assert "UNVERIFIED" in alien_resp.answer_markdown

    # Conversational greeting should not trigger UNVERIFIED codebase error
    hi_resp = orchestrator.run_query("hi")
    assert hi_resp.intent == "CONVERSATIONAL"
    assert len(hi_resp.tool_calls) == 0
    assert "CodeTrace AI Agent" in hi_resp.answer_markdown

    # Project overview question should trigger ARCHITECTURE_OVERVIEW
    overview_resp = orchestrator.run_query("dự án này đang làm về cái j?")
    assert overview_resp.intent == "ARCHITECTURE_OVERVIEW"
    assert overview_resp.execution_flow is not None
    assert len(overview_resp.execution_flow.nodes) >= 1


def test_7_knowledge_cache_and_incremental_invalidation(isolated_env):
    pid = isolated_env["project_id"]
    orchestrator1 = CodebaseUnderstandingOrchestrator(
        pid, db_path=isolated_env["db_path"], vectors_dir=isolated_env["vectors_dir"]
    )
    q = "Luồng đăng nhập của hệ thống đang hoạt động như thế nào?"
    first = orchestrator1.run_query(q)
    assert first.reused_cached_flow is False

    # Second identical query should hit verified_flows cache without re-running deep tools
    orchestrator2 = CodebaseUnderstandingOrchestrator(
        pid, db_path=isolated_env["db_path"], vectors_dir=isolated_env["vectors_dir"]
    )
    second = orchestrator2.run_query(q, conversation_id=first.conversation_id)
    assert second.reused_cached_flow is True

    # Modify auth_service.py on disk and run incremental re-index -> cached flow MUST become stale
    auth_file = isolated_env["repo_path"] / "backend/src/services/auth_service.py"
    auth_file.write_text(auth_file.read_text(encoding="utf-8") + "\n# Updated auth rule\n", encoding="utf-8")

    builder = CodebaseIndexBuilder(db_path=isolated_env["db_path"], vectors_dir=isolated_env["vectors_dir"])
    reindex_summary = builder.index_project(pid)
    assert reindex_summary["incremental"] is True
    assert reindex_summary["changed_files"] == 1

    with db_session(isolated_env["db_path"]) as conn:
        stale_row = conn.execute(
            "SELECT is_stale FROM verified_flows WHERE project_id = ?", (pid,)
        ).fetchone()
        assert stale_row["is_stale"] == 1


def test_8_fastapi_zip_upload_and_sse_streaming(isolated_env):
    # Build an in-memory ZIP archive from a minimalist FE+BE mini project
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "mini/frontend/App.tsx",
            'import axios from "axios";\nexport async function pingServer() { return await axios.get("/api/ping"); }\n',
        )
        zf.writestr(
            "mini/backend/routes.py",
            'from fastapi import APIRouter\nrouter = APIRouter()\n@router.get("/api/ping")\ndef ping_handler():\n    return {"pong": True}\n',
        )
    buf.seek(0)

    with TestClient(app) as client:
        up = client.post(
            "/api/projects/upload-zip",
            files={"file": ("mini_project.zip", buf.getvalue(), "application/zip")},
            data={"name": "Mini ZIP Project"},
        )
        assert up.status_code == 200, up.text
        zip_proj_id = up.json()["project"]["id"]

        # Test SSE stream endpoint
        events = []
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"project_id": zip_proj_id, "query": "How does pingServer flow work?"},
        ) as stream_res:
            assert stream_res.status_code == 200
            for line in stream_res.iter_lines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:].strip()))

        event_types = [e["type"] for e in events]
        assert "plan" in event_types
        assert "tool_call" in event_types
        assert "complete" in event_types
