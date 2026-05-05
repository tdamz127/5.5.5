from flask import Blueprint

# ==============================================================================
# 1. KHỞI TẠO BLUEPRINT CHÍNH
# ==============================================================================
# Phải khởi tạo trước để các file routes_web.py và routes_api.py có thể import
main_bp = Blueprint('main', __name__)

# ==============================================================================
# 2. ĐĂNG KÝ HÀM KHỞI TẠO DATABASE (CHẠY TRƯỚC MỖI REQUEST)
# ==============================================================================
from tasks import init_pending_db

# Hàm này sẽ kiểm tra và ALTER TABLE để thêm các cột mới (như scam_exempt_z) 
# nếu DB chưa có, đảm bảo không bao giờ bị lỗi "no such column"
main_bp.before_request(init_pending_db)

# ==============================================================================
# 3. NẠP TOÀN BỘ CÁC ROUTE VÀO BLUEPRINT
# ==============================================================================
# BẮT BUỘC phải import ở cuối file này (sau khi main_bp đã được tạo) 
# để các hàm @main_bp.route bên trong file hoạt động bình thường.
import routes_web
import routes_api
