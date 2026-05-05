from flask import Flask
from extensions import db, scheduler
from models import Setting
from routes import main_bp
import services
from sqlalchemy import text
import datetime
import logging

# 1. Khởi tạo app TRƯỚC
app = Flask(__name__)

# 2. Cấu hình ẩn log Werkzeug SAU KHI import logging
log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR) # Chỉ in ra khi có lỗi thực sự, ẩn các request GET/POST bình thường

# 3. Cấu hình app
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///p2p_bot.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SECRET_KEY'] = 'ijfhew864932hnvbu1268nf'

# Khởi tạo Database
db.init_app(app)
# ==============================================================================
# CẤU HÌNH BẢO MẬT (CHO PHÉP NHÚNG IFRAME TỪ NEXCOM.COM.VN)
# ==============================================================================
@app.after_request
def add_security_headers(response):
    # Xóa X-Frame-Options mặc định (nếu có) để không bị chặn Iframe
    if 'X-Frame-Options' in response.headers:
        del response.headers['X-Frame-Options']
        
    # Cấp quyền cho nexcom.com.vn (và các subdomain nếu có) được phép nhúng Bot
    response.headers['Content-Security-Policy'] = "frame-ancestors 'self' https://nexcom.com.vn https://*.nexcom.com.vn;"
    
    return response

# Đăng ký Template filter format số
@app.template_filter('format_num')
def format_num(value, round_int=False):
    try:
        f = float(value)
        if round_int or f.is_integer(): return "{:,.0f}".format(f)
        else:
            s = "{:,.3f}".format(f)
            return s.rstrip('0').rstrip('.') if '.' in s else s
    except: return value

# Đăng ký Template filter format thời gian (Ép chuẩn UTC+7)
@app.template_filter('format_time')
def format_time(timestamp_str):
    try:
        ts = int(timestamp_str) / 1000.0
        utc7_time = datetime.datetime.utcfromtimestamp(ts) + datetime.timedelta(hours=7)
        return utc7_time.strftime('%d/%m/%Y %H:%M:%S')
    except:
        return "N/A"

# Đăng ký Template filter dịch trạng thái đơn
@app.template_filter('order_status')
def order_status(status_code):
    status_map = {
        '5': {'text': 'Chờ on-chain', 'color': 'secondary'},
        '10': {'text': 'Chờ Thanh toán', 'color': 'warning'},
        '20': {'text': 'Chờ Mở khóa', 'color': 'info'},
        '30': {'text': 'Khiếu nại', 'color': 'danger'},
        '40': {'text': 'Đã Hủy', 'color': 'secondary'},
        '50': {'text': 'Đã Hoàn thành', 'color': 'success'},
        '60': {'text': 'Đang Thanh toán', 'color': 'primary'},
        '70': {'text': 'Thanh toán Lỗi', 'color': 'danger'},
        '80': {'text': 'Hủy ngoại lệ', 'color': 'secondary'},
        '90': {'text': 'Chờ chọn Token', 'color': 'secondary'},
        '100': {'text': 'Đang Phản đối', 'color': 'danger'},
        '110': {'text': 'Chờ Gửi phản đối', 'color': 'warning'}
    }
    return status_map.get(str(status_code), {'text': f'Unknown ({status_code})', 'color': 'dark'})
    
app.register_blueprint(main_bp)

def start_scheduler():
    with app.app_context():
        setting = Setting.query.first()
        interval = setting.cron_interval if setting else 5
        scheduler.add_job(services.background_job, args=[app], trigger='interval', minutes=interval, id='p2p_job', replace_existing=True, next_run_time=datetime.datetime.now())
        if not scheduler.running:
            scheduler.start()

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        # Chạy thử thêm các cột Database
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN outlier_n FLOAT DEFAULT 3.0')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN outlier_percent FLOAT DEFAULT 0.1')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN max_top_sell INTEGER DEFAULT 5')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN alert_threshold FLOAT DEFAULT 0.5')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE currency_margin ADD COLUMN alert_threshold FLOAT DEFAULT 0.0')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN margin_share_pct FLOAT DEFAULT 50.0')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN scam_min_usdt FLOAT DEFAULT 200.0')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN scam_history_usdt FLOAT DEFAULT 150.0')); db.session.commit()
        except: pass
        try: db.session.execute(text('ALTER TABLE setting ADD COLUMN scam_spike_percent FLOAT DEFAULT 300.0')); db.session.commit()
        except: pass
        try: db.session.execute(text("ALTER TABLE setting ADD COLUMN blacklist_countries TEXT DEFAULT ''")); db.session.commit()
        except: pass
        try: db.session.execute(text("ALTER TABLE setting ADD COLUMN whitelist_countries TEXT DEFAULT ''")); db.session.commit()
        except: pass
        
        if not Setting.query.first():
            db.session.add(Setting(cron_interval=5, min_max_diff=0.0, min_usdt_limit=0.0, max_usdt_limit=0.0, min_execute_rate=0.0, outlier_n=3.0, outlier_percent=0.1, max_top_sell=5, alert_threshold=0.5, scam_min_usdt=200.0, scam_history_usdt=150.0, scam_spike_percent=300.0, blacklist_countries="", whitelist_countries=""))
            db.session.commit()
            
        start_scheduler()
        
    app.run(host='0.0.0.0', port=80, debug=False, use_reloader=False)