# Kịch Bản Demo Hệ Thống (Step-by-Step Demo Playbook)

Tài liệu này hướng dẫn kịch bản trình diễn trực tiếp toàn bộ năng lực của **AI Codebase Understanding Agent** trong 5–7 phút, bám sát toàn bộ tiêu chí đánh giá của dự án.

---

## Bước 0: Khởi động & Lập chỉ mục Codebase (30 giây)

1. Chạy `./start.sh` tại thư mục gốc và mở `http://localhost:3000`.
2. Nhấn nút **"Load Sample Fullstack App (ShopFlow Commerce)"** (hoặc nhấn **Import Project** → upload file `.zip` / nhập đường dẫn Git).
3. **Điểm nhấn trình diễn:**
   - Thanh trạng thái hiển thị ngay **`Index Ready`**, `24 files`, `76 symbols`, `80 graph edges` và mã Git commit hiện tại.
   - Mở **Project Dashboard** ở thanh trên cùng để xem phân bổ tầng `FE: 6 | BE: 13 | DB: 2` và ngôn ngữ `Python, TypeScript, TSX`.
   - Tại cột trái **Code Explorer**, gõ tìm nhanh symbol `authenticate` hoặc duyệt cây thư mục để mở code có đánh số dòng.

---

## Kịch bản 1 (Use Case 1): Tìm hiểu một chức năng có sẵn xuyên 3 tầng

- **Câu hỏi nhập vào Agent:**
  > `Luồng đăng nhập của hệ thống đang hoạt động như thế nào?`
- **Quan sát trên giao diện:**
  1. **Agent Investigation Plan** xuất hiện trực tiếp với 4 mục tiêu từ Frontend → HTTP Bridge → Backend Service → Database Model và lần lượt chuyển sang dấu tích xanh `verified`.
  2. Mở rộng mục **Codebase Tools Executed** để chứng minh Agent thực sự gọi `symbol_search`, `file_search`, `dependency_analyzer`, `ast_analyzer` và `code_reader`.
  3. Tại cột phải tab **Execution Flow**, sơ đồ **Mermaid `sequenceDiagram`** tự động hiển thị trọn vẹn chuỗi gọi:
     `LoginForm` (`LoginForm.tsx`) → `loginUser` (`authApi.ts`) → `POST /api/auth/login` → `login_endpoint` (`auth_routes.py`) → `AuthController.login` → `AuthService.authenticate_user` → `UserRepository.find_by_email` → `UserModel` (bảng `users`).
  4. Click vào bất kỳ thẻ node nào hoặc chip trích dẫn `` `backend/src/services/auth_service.py:L22-L58` `` để chuyển ngay sang **Source Viewer** với vùng dòng code được tô sáng.

---

## Kịch bản 2 (Use Case 2): Đề xuất vị trí chỉnh sửa cho yêu cầu phát triển mới

- **Câu hỏi nhập vào Agent:**
  > `Tôi muốn bổ sung chức năng khóa tài khoản sau 5 lần đăng nhập sai. Tôi cần chỉnh sửa những file nào?`
- **Quan sát trên giao diện:**
  1. Agent tự chuyển sang tab **Change Impact** ở cột phải.
  2. Danh sách vị trí cần sửa được phân loại rõ ràng kèm căn cứ dòng code thực tế:
     - **`MUST CHANGE`**:
       - `backend/src/models/user_model.py` (`UserModel`): bổ sung trường đếm số lần đăng nhập sai & thời điểm/trạng thái khóa vào bảng `users`.
       - `backend/src/repositories/user_repository.py` (`UserRepository`): thêm hàm cập nhật/reset số lần đăng nhập sai.
       - `backend/src/services/auth_service.py` (`AuthService.authenticate_user`): kiểm tra trạng thái khóa trước khi đối chiếu mật khẩu, tăng bộ đếm khi `verify_password` trả về `False` và khóa tài khoản khi chạm ngưỡng 5 lần.
     - **`SHOULD CHECK`**:
       - `backend/src/routes/auth_routes.py` & `auth_controller.py`: kiểm tra HTTP status code trả về (ví dụ `423 Locked` / `403`).
       - `frontend/src/components/auth/LoginForm.tsx` & `authApi.ts`: kiểm tra hiển thị thông báo lỗi tài khoản bị khóa cho người dùng.
     - **`Tests to Add / Verify`**: chỉ thẳng tới `backend/tests/test_auth_service.py`.

---

## Kịch bản 3 (Use Case 3): Truy vết luồng dữ liệu từ Database lên Giao diện

- **Câu hỏi nhập vào Agent:**
  > `Dữ liệu thông tin người dùng được lấy từ Database và hiển thị trên giao diện như thế nào?`
- **Quan sát trên giao diện:**
  - Agent truy vết chính xác lời gọi `fetch("/api/users/profile")` từ `UserProfileCard.tsx` → `userApi.ts` → `user_routes.py` → `UserController.get_profile` → `UserService.get_user_profile` (kết hợp cả `UserRepository.find_by_id` trên `UserModel` lẫn `OrderRepository.count_orders_by_user` trên `OrderModel` để tính `totalOrders`!) rồi trả DTO hiển thị lên UI.

---

## Kịch bản 4 (Use Case 4): Phân tích tác động phụ thuộc (Impact Analysis)

- **Câu hỏi nhập vào Agent:**
  > `Nếu thay đổi UserService thì những module nào có thể bị ảnh hưởng?`
- **Quan sát trên giao diện:**
  - Sơ đồ Mermaid chuyển sang dạng **Dependency Graph** tô đỏ node gốc `UserService`.
  - Agent phát hiện không chỉ `UserController` và `UserProfileCard`, mà cả **luồng Đặt hàng** (`OrderService.create_order` → `OrderController` → `OrderForm` do `OrderService` gọi `self.user_service.ensure_active_customer(user_id)`) cùng file test `backend/tests/test_order_service.py` đều bị ảnh hưởng! Đây là minh chứng rõ nhất cho giá trị của đồ thị phụ thuộc ngược mà tìm kiếm tên file thông thường dễ bỏ sót.

---

## Kịch bản 5: Kiểm chứng Context Reuse & Chống Bịa Đặt (Anti-Hallucination)

1. **Tái sử dụng Knowledge Cache:** Hỏi lại câu `Luồng đăng nhập của hệ thống đang hoạt động như thế nào?` → xuất hiện nhãn xanh **`Knowledge Cache Hit`** phản hồi tức thì mà không tốn tài nguyên quét lại toàn bộ cây code.
2. **Chống Hallucination:** Hỏi một tính năng không hề tồn tại trong source code:
   > `Luồng thanh toán bằng ví Bitcoin Web3 trong dự án hoạt động thế nào?`
   - Agent thực hiện tìm kiếm trên Index, đánh dấu các bước kế hoạch là `unverified` và trả lời rõ ràng **`UNVERIFIED / NOT PRESENT IN CODEBASE`** — tuyệt đối không bịa ra file `bitcoinService.ts` hay `WalletModel`.
