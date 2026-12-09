# CodeTrace AI — AI Codebase Understanding Agent

Hệ thống **AI Agent phân tích và hiểu toàn bộ kiến trúc mã nguồn dự án** — hỗ trợ Developer và Tech Lead tự động lập kế hoạch nghiên cứu codebase, truy vết luồng thực thi xuyên tầng (`Frontend → Backend → Database`), dựng sơ đồ kiến trúc/luồng bằng **Mermaid**, và xác định chính xác danh sách vị trí file/dòng code cần chỉnh sửa (`MUST CHANGE`, `SHOULD CHECK`, `OPTIONAL`) khi tiếp nhận yêu cầu phát triển mới.

> **Điểm khác biệt cốt lõi:** Đây **không** phải chatbot hỏi đáp dựa trên RAG cắt đoạn văn bản thông thường. Hệ thống xây dựng **Structural AST & Dependency Graph Index** bằng **Tree-sitter**, điều phối qua **LangGraph State Machine** với **6 công cụ chuyên biệt tương tác trực tiếp source code**, đảm bảo mọi kết luận đều đính kèm trích dẫn file & dòng code thực tế (`file_path:Lstart-Lend`).

---

## 1. Tính năng nổi bật

1. **Đa nguồn tiếp nhận & Incremental Indexing:**
   - Upload file nén `.zip`, trỏ tới thư mục dự án trên máy (`Local Folder`), hoặc clone trực tiếp từ `Git Repository URL`.
   - Hỗ trợ sẵn dự án mẫu Fullstack **ShopFlow Commerce** (React/TypeScript + FastAPI + SQLAlchemy + Git History) chỉ với 1 cú nhấp chuột.
   - Tự động loại bỏ `node_modules`, `.git`, `dist`, `build`, `__pycache__`, file binary và file dung lượng lớn.
   - Khi có Git commit mới hoặc file thay đổi, chỉ index lại phần thay đổi (SHA-256 diff) và tự động đánh dấu `is_stale` các luồng nghiệp vụ liên quan trong bộ nhớ đệm.
2. **Codebase Knowledge Index 3 lớp:**
   - **AST & Cross-Layer Graph (Tree-sitter + SQLite):** Phân tích `class`, `function`, `method`, React `component`, `import/export`, lời gọi hàm, nối cầu HTTP giữa Frontend (`fetch`/`axios`) ↔ Backend Route (`@router.post`/`router.get`) ↔ ORM Models (`SQLAlchemy`/`Prisma`/`TypeORM`).
   - **Lexical Code Search (SQLite FTS5 BM25):** Hỗ trợ tách từ `camelCase` và `snake_case`.
   - **Semantic Concept Vector Store (FAISS):** Hỗ trợ truy vấn ngữ nghĩa song ngữ Việt – Anh.
3. **LangGraph Orchestrator & 6 Agent Tools:**
   - Lập kế hoạch điều tra động (`Investigation Plan`) và tự động phối hợp 6 Tools: `file_search`, `symbol_search`, `ast_analyzer`, `dependency_analyzer`, `code_reader`, `git_analyzer`.
   - Tuân thủ quy tắc **Zero-Assumption / Anti-Hallucination**: không tự suy diễn theo tên file, không bịa đặt file/function không tồn tại.
4. **Developer IDE Workspace (Next.js + Mermaid.js + SSE Streaming):**
   - Stream trực tiếp kế hoạch của Agent và từng bước gọi Tool theo thời gian thực qua Server-Sent Events (SSE).
   - Hiển thị sơ đồ `sequenceDiagram`, `flowchart`, `architecture`, `dependency` tương tác + bảng phân tích `Change Impact Analysis` với khả năng click mở trực tiếp dòng code trong **Source Code Viewer**.

---

## 2. Cấu trúc thư mục

```text
Checkponit/
├── backend/                     # FastAPI + LangGraph + Tree-sitter + SQLite FTS5 + FAISS
│   ├── app/
│   │   ├── agent/               # LangGraph StateGraph orchestrator & Mermaid compiler
│   │   ├── api/                 # REST & SSE Streaming endpoints
│   │   ├── db/                  # SQLite WAL + FTS5 schema & FAISS semantic vector store
│   │   ├── indexer/             # Tree-sitter multi-lang AST extractor & Cross-layer linker
│   │   ├── ingestion/           # ZIP / Git / Local scanner & layer classifier
│   │   ├── schemas/             # Pydantic contracts (FlowGraph, ChangeImpact, Citations)
│   │   └── tools/               # 6 Agent Code Tools + Hybrid RRF Search
│   ├── tests/                   # Bộ kiểm thử tự động pytest (8 kịch bản end-to-end)
│   └── requirements.txt
├── frontend/                    # Next.js 14 + TypeScript + TailwindCSS + Mermaid.js
│   └── src/
│       ├── app/                 # Workspace 3 cột & Project Dashboard Drawer
│       ├── components/          # CodeExplorer, VisualInspector, MermaidDiagram, Modals
│       ├── lib/                 # REST & SSE streaming client
│       └── types/               # TypeScript contracts
├── sample_target_app/           # Dự án Fullstack mẫu (React/TSX + FastAPI + SQLAlchemy + Git)
├── docs/                        # Tài liệu kiến trúc, Workflow, đặc tả Tools & kịch bản Demo
└── start.sh                     # Script khởi chạy đồng thời Backend & Frontend
```

---

## 3. Hướng dẫn cài đặt & khởi chạy nhanh

### Yêu cầu môi trường
- **Python** >= 3.11 (đã kiểm thử trên Python 3.12)
- **Node.js** >= 18 (đã kiểm thử trên Node v22)
- **Git** >= 2.30

### Bước 1: Cấu hình LLM API Key (Tùy chọn)
Hệ thống hoạt động ngay lập tức với chế độ suy luận đồ thị AST xác định (`Deterministic AST Graph Mode`), và tự động nâng cấp lên tổng hợp ngôn ngữ tự nhiên chuyên sâu khi cấu hình **Google Gemini** hoặc **OpenAI** (qua file `backend/.env` hoặc trực tiếp tại nút **Settings** trên giao diện web):

```bash
cp backend/.env.example backend/.env
# Điền GEMINI_API_KEY hoặc OPENAI_API_KEY vào backend/.env nếu có
```

### Bước 2: Khởi chạy toàn bộ hệ thống
```bash
chmod +x start.sh
./start.sh
```
Hoặc chạy riêng từng dịch vụ:

```bash
# Terminal 1 - Backend FastAPI (Port 8000)
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8000

# Terminal 2 - Frontend Next.js (Port 3000)
cd frontend
npm run dev
```

Mở trình duyệt tại **`http://localhost:3000`**, nhấn **"Load Sample Fullstack App (ShopFlow Commerce)"** (hoặc import dự án của bạn) và trải nghiệm ngay!

---

## 4. Chạy bộ kiểm thử tự động (Testing - Giai đoạn 3)

```bash
cd backend
.venv/bin/pytest -v
```

---

## 5. Tài liệu chi tiết (Documentation - Giai đoạn 4)

- [Mô tả bài toán, Kiến trúc hệ thống, Agent Workflow & Đặc tả 6 Tools](docs/ARCHITECTURE_AND_WORKFLOW.md)
- [Kịch bản Demo từng bước (4 Use Cases chuẩn & Kiểm chứng chống Hallucination)](docs/DEMO_SCRIPT.md)
