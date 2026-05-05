# File này hiện tại chỉ đóng vai trò là Loader (Nạp các file đã tách nhỏ)
# Điều này giúp dễ bảo trì mã nguồn mà không ảnh hưởng tới main_bp của hệ thống.

from routes import main_bp

# Import Cài đặt & Quản lý Markets
from routes_settings import *

# Import các trang Giao diện xem dữ liệu
from routes_views import *

# Import logic Auto Ads & Auto Orders Bybit
from routes_auto_ads import *