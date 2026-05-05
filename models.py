from extensions import db

class Market(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    currency = db.Column(db.String(10), unique=True, nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    is_auto = db.Column(db.Boolean, default=False)

class CurrencyMargin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    currency = db.Column(db.String(10), unique=True, nullable=False)
    margin = db.Column(db.Float, default=0.0)
    alert_threshold = db.Column(db.Float, default=0.0)
    note = db.Column(db.String(255), default="")
    max_top_sell = db.Column(db.Integer, default=5)
    margin_share_pct = db.Column(db.Float, default=50.0)

class Setting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    cron_interval = db.Column(db.Integer, default=5)
    min_max_diff = db.Column(db.Float, default=0.0)
    min_usdt_limit = db.Column(db.Float, default=0.0)
    max_usdt_limit = db.Column(db.Float, default=0.0)
    min_execute_rate = db.Column(db.Float, default=0.0)
    outlier_n = db.Column(db.Float, default=3.0)
    outlier_percent = db.Column(db.Float, default=0.1)
    max_top_sell = db.Column(db.Integer, default=5)
    alert_threshold = db.Column(db.Float, default=0.5)
    margin_share_pct = db.Column(db.Float, default=50.0)
    
    # --- CÁC CỘT MỚI: CẤU HÌNH LỌC SCAM ---
    scam_min_usdt = db.Column(db.Float, default=200.0)
    scam_history_usdt = db.Column(db.Float, default=150.0)
    scam_spike_percent = db.Column(db.Float, default=300.0)
    
    # CẤP ĐỘ 2
    scam_spike_percent_tier2 = db.Column(db.Float, default=1000.0)
    
    scam_exempt_volume = db.Column(db.Float, default=50000.0)
    scam_exempt_avg = db.Column(db.Float, default=500.0)
    scam_exempt_z = db.Column(db.Float, default=500000.0) # NGƯỠNG MIỄN TRỪ TỐI THƯỢNG
    
    # --- CÁC CỘT MỚI: BLACKLIST & WHITELIST ---
    blacklist_countries = db.Column(db.Text, default="")
    whitelist_countries = db.Column(db.Text, default="")

class P2PData(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    currency = db.Column(db.String(10))
    side = db.Column(db.String(10))
    advertiser = db.Column(db.String(100))
    recent_order_num = db.Column(db.String(50))
    recent_execute_rate = db.Column(db.String(50))
    price = db.Column(db.String(50))
    last_quantity = db.Column(db.String(50))
    min_amount = db.Column(db.String(50))
    max_amount = db.Column(db.String(50))
    payments = db.Column(db.String(500))
    timestamp = db.Column(db.String(50))

class APIAccount(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    api_key = db.Column(db.String(100), unique=True, nullable=False)
    api_secret = db.Column(db.String(100), nullable=False)

class OptimalPrice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    currency = db.Column(db.String(10))
    payments = db.Column(db.String(500))
    prev_buy_price = db.Column(db.Float, default=0.0)
    prev_sell_price = db.Column(db.Float, default=0.0)