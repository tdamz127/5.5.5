import sqlite3

AUTO_ADS_DB = 'auto_ads_cache.db'

ORDER_STATUS_MAP = {
    '5': 'Chờ On-chain',
    '10': 'Chờ Thanh toán',
    '20': 'Chờ Mở khóa',
    '30': 'Đang Khiếu nại',
    '90': 'Chờ chọn Token',
    '100': 'Đang Phản đối',
    '110': 'Chờ Gửi phản đối'
}

def get_auto_ads_conn():
    conn = sqlite3.connect(AUTO_ADS_DB, timeout=20.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def fmt_num(val_str):
    try:
        f = float(str(val_str).replace(',', ''))
        return f"{int(f):,}" if f.is_integer() else f"{f:,.4f}".rstrip('0').rstrip('.')
    except: 
        return str(val_str)