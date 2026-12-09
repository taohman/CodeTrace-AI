# Tài Liệu Kiến Trúc, Agent Workflow & Đặc Tả Công Cụ

## 1. Mô Tả Bài Toán & Giải Pháp

### 1.1. Vấn đề của Developer trong Codebase lớn
Khi tiếp nhận một dự án mới hoặc một yêu cầu thay đổi nghiệp vụ trên codebase nhiều tầng, Developer thường mất hàng giờ để trả lời các câu hỏi:
- Luồng dữ liệu của một tính năng đi từ component giao diện nào, gọi API nào, qua controller/service nào và ghi vào bảng Database nào?
- Nếu sửa một hàm trong `UserService`, những API hay màn hình nào khác đang phụ thuộc vào nó có nguy cơ bị lỗi?
- Để thêm một quy tắc nghiệp vụ mới (ví dụ: khóa tài khoản sau 5 lần đăng nhập sai), đâu là danh sách đầy đủ các file **bắt buộc phải sửa** và các file **cần kiểm tra**?

Các chatbot RAG truyền thống cắt mã nguồn thành từng đoạn văn bản rời rạc khiến cấu trúc AST bị phá vỡ, không thể nối lời gọi HTTP xuyên ngôn ngữ (TypeScript ↔ Python) và không có đồ thị phụ thuộc ngược (Reverse Call Graph).

### 1.2. Giải pháp: Graph-Backed Autonomous Codebase Agent
Ứng dụng kết hợp **Tree-sitter Multi-Language AST Graph**, **Hybrid Search (SQLite FTS5 + FAISS)** và **LangGraph Agentic State Machine** để chủ động lập kế hoạch, lựa chọn công cụ truy xuất mã nguồn theo từng bước và đối chiếu bằng chứng thực tế trước khi kết luận.

---

## 2. Sơ Đồ Kiến Trúc Hệ Thống (System Architecture Diagram)

```mermaid
flowchart TD
    Dev["Developer / Tech Lead"] --> NextUI["Next.js Workspace UI (Explorer + Live Chat + Mermaid + Impact)"]
    NextUI -- "REST + SSE Event Stream" --> FastAPI["FastAPI Backend Gateway"]

    subgraph Pipeline["Ingestion & Tree-sitter Indexing Engine"]
        Loader["Repo Loader (ZIP / Local Folder / Git Clone)"]
        Classifier["File Filter & Architectural Layer Classifier"]
        TSParser["Tree-sitter AST Extractor (TS / TSX / JS / Python)"]
        Bridge["Cross-Layer Linker (Imports, Calls, HTTP Endpoints, ORM Models)"]
        Loader --> Classifier --> TSParser --> Bridge
    end

    subgraph IndexStore["Hybrid Codebase Knowledge Index"]
        SQLite[("SQLite WAL (Projects, Files, Symbols, Edges, API Endpoints, Verified Flows)")]
        FTS5[("SQLite FTS5 (Identifier & Code Lexical BM25)")]
        FAISS[("FAISS Vector Index (Bilingual Semantic Symbol Embeddings)")]
    end

    subgraph Orchestrator["LangGraph AI Agent Orchestrator"]
        N1["1. analyze_intent"] --> N2["2. check_knowledge_cache"]
        N2 -- "Cache Miss / Stale" --> N3["3. build_plan"]
        N2 -- "Cache Hit" --> N6["6. synthesize_output"]
        N3 --> N4["4. investigate_with_tools"]
        N4 --> N5["5. verify_completeness"]
        N5 -- "Expand Deeper Hop" --> N4
        N5 -- "Verified / Budget Reached" --> N6
    end

    FastAPI --> Loader
    FastAPI --> N1
    Bridge --> SQLite & FTS5 & FAISS
    N4 --> Tools["6 Codebase Tools (File, Symbol, AST, Dependency, Reader, Git)"]
    Tools --> SQLite & FTS5 & FAISS
```

---

## 3. Sơ Đồ Luồng Hoạt Động Của AI Agent (Agent Workflow Diagram)

```mermaid
sequenceDiagram
    autonumber
    participant U as "Developer"
    participant API as "FastAPI SSE Stream"
    participant LG as "LangGraph Orchestrator"
    participant T as "6 Codebase Tools"
    participant IDX as "SQLite Graph + FTS5 + FAISS"

    U->>API: Gửi câu hỏi ngôn ngữ tự nhiên (POST /api/chat/stream)
    API->>LG: Khởi tạo AgentGraphState + Lịch sử hội thoại
    LG->>LG: Phân loại Intent (FLOW_TRACE | FEATURE_MODIFICATION | IMPACT_ANALYSIS | ARCHITECTURE)
    LG->>IDX: Kiểm tra bảng verified_flows (is_stale = 0)
    alt Chưa có Cache hoặc đã Stale do Git commit mới
        LG-->>API: Stream SSE [type="plan"] (Checklist mục tiêu theo từng tầng)
        LG->>T: Pha 1 - Anchor Discovery (symbol_search + file_search theo RRF)
        T->>IDX: Truy vấn FTS5 BM25 + FAISS Cosine Similarity
        LG-->>API: Stream SSE [type="tool_call"]
        LG->>T: Pha 2 - Structural Traversal (dependency_analyzer + ast_analyzer)
        T->>IDX: Duyệt đồ thị đa bước (CALLS, HTTP_CALLS, USES_MODEL, IMPORTS)
        LG-->>API: Stream SSE [type="tool_call"]
        LG->>T: Pha 3 - Targeted Verification (code_reader Lstart..Lend + git_analyzer)
        LG-->>API: Stream SSE [type="tool_call"]
        LG->>LG: Kiểm chứng chuỗi bằng chứng & chống Hallucination
    end
    LG->>LG: Biên dịch sơ đồ Mermaid + Phân loại MUST CHANGE / SHOULD CHECK / OPTIONAL
    LG->>IDX: Lưu verified_flow & lịch sử messages
    LG-->>API: Stream SSE [type="complete"]
    API-->>U: Hiển thị báo cáo, sơ đồ Mermaid tương tác & danh sách file cần sửa
```

---

## 4. Mô Tả Chi Tiết 6 Agent Tools

| STT | Tên Tool | Chức năng cốt lõi | Đầu vào chính | Đầu ra & Vai trò trong truy vết |
| :-: | :--- | :--- | :--- | :--- |
| 1 | `file_search` | Tìm kiếm file theo tên đường dẫn, từ khóa FTS5 và ngữ nghĩa vector (RRF). | `query`, `mode`, `layer_filter`, `top_k` | Trả về đường dẫn, tầng kiến trúc (`frontend`/`backend`/`database`/`test`), ngôn ngữ và dòng preview khớp từ khóa. |
| 2 | `symbol_search` | Tìm kiếm chính xác hoặc ngữ nghĩa các `class`, `function`, `method`, `component`, `route`, `model`. | `query`, `symbol_kinds`, `layer_filter`, `top_k` | Trả về `qualified_name`, `relative_path`, `start_line`, `end_line`, `signature` làm điểm mỏ neo (anchor) cho Agent. |
| 3 | `ast_analyzer` | Phân tích cấu trúc cú pháp Tree-sitter trực tiếp trên file/symbol. | `relative_path`, `symbol_name` | Trích xuất danh sách `imports`, các hàm khai báo, lời gọi hàm bên trong (`outgoing_calls`) và `http_endpoints`. |
| 4 | `dependency_analyzer` | Duyệt đồ thị phụ thuộc đa bước (BFS) xuôi, ngược và nối cầu API xuyên tầng. | `target`, `direction` (`downstream_callees` \| `upstream_callers` \| `api_bridge`), `max_depth` | Nối chuỗi thực thi `FE → HTTP → BE Route → Controller → Service → Repo → DB Model` hoặc tìm mọi module bị ảnh hưởng khi sửa code. |
| 5 | `code_reader` | Đọc nội dung mã nguồn có đánh số dòng tại đúng phạm vi hàm cần kiểm chứng. | `relative_path`, `start_line`, `end_line`, `symbol_name` | Trả về tối đa 180 dòng code đánh số `L001 \| ...` giúp tối ưu token và trích dẫn dòng chính xác 100%. |
| 6 | `git_analyzer` | Phân tích lịch sử commit và độ kết dính thay đổi file (`co-change coupling`). | `relative_path`, `mode` (`file_history` \| `co_changed_files`), `limit` | Xác định lịch sử chỉnh sửa gần đây và gợi ý các file/test thường phải cập nhật cùng nhau trong cùng một commit. |
