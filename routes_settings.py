from flask import render_template, request, redirect, url_for, render_template_string, session
from sqlalchemy import text
from extensions import db, scheduler
from models import Market, CurrencyMargin, Setting
import services
from constants import ALL_COUNTRIES
from routes import main_bp

@main_bp.route('/update_payment_filters', methods=['POST'])
def update_payment_filters():
    wp_data = services.fetch_wp_market_config()
    try:
        with db.engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL;"))
            conn.execute(text("CREATE TABLE IF NOT EXISTS payment_filters (currency TEXT PRIMARY KEY, disabled_payments TEXT)"))
            for row in wp_data:
                fiat = row['fiat']
                full_payments = row['payments_mapped']
                active_from_form = request.form.getlist(f"active_payments_{fiat}[]")
                disabled_str = ",".join([p for p in full_payments if p not in active_from_form])
                conn.execute(text("INSERT OR REPLACE INTO payment_filters (currency, disabled_payments) VALUES (:c, :d)"), {"c": fiat, "d": disabled_str})
            conn.commit()
    except Exception as e:
        print("Lỗi update payment filters:", e)
        
    services.fetch_wp_market_config(force=True)
    return redirect(url_for('main.settings_page'))

@main_bp.route('/', methods=['GET', 'POST'])
def settings_page():
    if request.method == 'POST' and 'password' in request.form:
        if request.form.get('password') == 'admin123':
            session['settings_logged_in'] = True
            return redirect(url_for('main.settings_page'))
        else:
            return render_template_string('''
                <div style="max-width: 400px; margin: 100px auto; padding: 30px; font-family: Arial; border: 1px solid #e0e0e0; border-radius: 10px; box-shadow: 0 4px 12px rgba(0,0,0,0.1); background: white;">
                    <h3 style="text-align: center; color: #333; margin-bottom: 20px;">🔒 Xác thực Quản trị</h3>
                    <p style="color: #dc3545; text-align: center; margin-bottom: 20px;">Sai mật khẩu, vui lòng thử lại!</p>
                    <form method="POST" style="display: flex; flex-direction: column; gap: 15px;">
                        <input type="password" name="password" placeholder="Nhập mật khẩu..." required autofocus style="padding: 12px; font-size: 16px; border: 1px solid #ccc; border-radius: 6px; outline: none;">
                        <button type="submit" style="padding: 12px; font-size: 16px; background-color: #0d6efd; color: white; border: none; border-radius: 6px; cursor: pointer; font-weight: bold;">Đăng Nhập</button>
                    </form>
                </div>
            ''')
            
    if not session.get('settings_logged_in'):
        return render_template_string('''
            <div style="max-width: 400px; margin: 100px auto; padding: 30px; font-family: Arial; border: 1px solid #e0e0e0; border-radius: 10px; box-shadow: 0 4px 12px rgba(0,0,0,0.1); background: white;">
                <h3 style="text-align: center; color: #333; margin-bottom: 20px;">🔒 Xác thực Quản trị</h3>
                <form method="POST" style="display: flex; flex-direction: column; gap: 15px;">
                    <input type="password" name="password" placeholder="Nhập mật khẩu..." required autofocus style="padding: 12px; font-size: 16px; border: 1px solid #ccc; border-radius: 6px; outline: none;">
                    <button type="submit" style="padding: 12px; font-size: 16px; background-color: #0d6efd; color: white; border: none; border-radius: 6px; cursor: pointer; font-weight: bold;">Đăng Nhập</button>
                </form>
            </div>
        ''')

    wp_data = services.fetch_wp_market_config()
    markets_auto = Market.query.filter_by(is_auto=True).all()
    markets_manual = Market.query.filter_by(is_auto=False).all()
    margins_db = CurrencyMargin.query.all()
    
    margins = {m.currency: m.margin for m in margins_db}
    alerts = {m.currency: m.alert_threshold for m in margins_db}
    notes = {m.currency: (m.note or "") for m in margins_db}
    max_top_sells = {m.currency: (m.max_top_sell if m.max_top_sell is not None else 5) for m in margins_db}
    margin_share_pcts = {m.currency: (m.margin_share_pct if m.margin_share_pct is not None else 50.0) for m in margins_db}
    
    setting = Setting.query.first()
    current_blacklist = [c.strip() for c in setting.blacklist_countries.split(',') if c.strip()] if setting and setting.blacklist_countries else []
    current_whitelist = [c.strip() for c in setting.whitelist_countries.split(',') if c.strip()] if setting and setting.whitelist_countries else []
        
    return render_template('settings.html', 
                           markets_auto=markets_auto, 
                           markets_manual=markets_manual, 
                           setting=setting, 
                           wp_data=wp_data, 
                           wp_last_update=services.WP_CONFIG_LAST_UPDATE_STR, 
                           margins=margins, 
                           alerts=alerts, 
                           notes=notes, 
                           max_top_sells=max_top_sells, 
                           margin_share_pcts=margin_share_pcts, 
                           all_countries=ALL_COUNTRIES, 
                           current_blacklist=current_blacklist, 
                           current_whitelist=current_whitelist)

@main_bp.route('/add_market', methods=['POST'])
def add_market():
    currency = request.form.get('currency').upper().strip()
    if currency and not Market.query.filter_by(currency=currency).first():
        db.session.add(Market(currency=currency, is_auto=False))
        db.session.commit()
    return redirect(url_for('main.settings_page'))

@main_bp.route('/toggle_market/<int:id>')
def toggle_market(id):
    market = Market.query.get(id)
    if market and not market.is_auto:
        market.is_active = not market.is_active
        db.session.commit()
    return redirect(url_for('main.settings_page'))

@main_bp.route('/delete_market/<int:id>')
def delete_market(id):
    market = Market.query.get(id)
    if market and not market.is_auto:
        db.session.delete(market)
        db.session.commit()
    return redirect(url_for('main.settings_page'))

@main_bp.route('/update_margins', methods=['POST'])
def update_margins():
    currencies = set()
    for key in request.form.keys():
        if key.startswith('margin_'): currencies.add(key.replace('margin_', ''))
        elif key.startswith('alert_'): currencies.add(key.replace('alert_', ''))
        elif key.startswith('note_'): currencies.add(key.replace('note_', ''))
        elif key.startswith('max_top_sell_'): currencies.add(key.replace('max_top_sell_', ''))
        elif key.startswith('margin_share_pct_'): currencies.add(key.replace('margin_share_pct_', ''))
        
    for currency in currencies:
        m_val = float(request.form.get(f'margin_{currency}', 0)) if request.form.get(f'margin_{currency}') else 0.0
        a_val = float(request.form.get(f'alert_{currency}', 0)) if request.form.get(f'alert_{currency}') else 0.0
        n_val = request.form.get(f'note_{currency}', '').strip()
        max_top_val = int(request.form.get(f'max_top_sell_{currency}', 5)) if request.form.get(f'max_top_sell_{currency}') else 5
        margin_share_val = float(request.form.get(f'margin_share_pct_{currency}', 50.0)) if request.form.get(f'margin_share_pct_{currency}') else 50.0
        
        record = CurrencyMargin.query.filter_by(currency=currency).first()
        if record:
            record.margin = m_val
            record.alert_threshold = a_val
            record.note = n_val
            record.max_top_sell = max_top_val
            record.margin_share_pct = margin_share_val
        else:
            db.session.add(CurrencyMargin(
                currency=currency, 
                margin=m_val, 
                alert_threshold=a_val, 
                note=n_val, 
                max_top_sell=max_top_val, 
                margin_share_pct=margin_share_val
            ))
            
    db.session.commit()
    return redirect(url_for('main.settings_page'))

@main_bp.route('/update_cron', methods=['POST'])
def update_cron():
    import time
    interval = int(request.form.get('interval', 5))
    min_max_diff = float(request.form.get('min_max_diff', 0)) if request.form.get('min_max_diff') else 0.0
    min_usdt_limit = float(request.form.get('min_usdt_limit', 0)) if request.form.get('min_usdt_limit') else 0.0
    max_usdt_limit = float(request.form.get('max_usdt_limit', 0)) if request.form.get('max_usdt_limit') else 0.0
    min_execute_rate = float(request.form.get('min_execute_rate', 0)) if request.form.get('min_execute_rate') else 0.0
    outlier_n = float(request.form.get('outlier_n', 3.0)) if request.form.get('outlier_n') else 3.0
    outlier_percent = float(request.form.get('outlier_percent', 0.1)) if request.form.get('outlier_percent') else 0.1
    alert_threshold = float(request.form.get('alert_threshold', 0.5)) if request.form.get('alert_threshold') else 0.5
    
    scam_min_usdt = float(request.form.get('scam_min_usdt', 200.0)) if request.form.get('scam_min_usdt') else 200.0
    scam_history_usdt = float(request.form.get('scam_history_usdt', 150.0)) if request.form.get('scam_history_usdt') else 150.0
    scam_spike_percent = float(request.form.get('scam_spike_percent', 300.0)) if request.form.get('scam_spike_percent') else 300.0
    scam_spike_percent_tier2 = float(request.form.get('scam_spike_percent_tier2', 1000.0)) if request.form.get('scam_spike_percent_tier2') else 1000.0
    
    scam_exempt_volume = float(request.form.get('scam_exempt_volume', 50000.0)) if request.form.get('scam_exempt_volume') else 50000.0
    scam_exempt_avg = float(request.form.get('scam_exempt_avg', 500.0)) if request.form.get('scam_exempt_avg') else 500.0
    scam_exempt_z = float(request.form.get('scam_exempt_z', 500000.0)) if request.form.get('scam_exempt_z') else 500000.0

    blacklist_str = ",".join(request.form.getlist('blacklist_countries[]'))
    whitelist_str = ",".join(request.form.getlist('whitelist_countries[]'))

    for _ in range(10):
        try:
            with db.engine.connect() as conn:
                conn.execute(text("PRAGMA journal_mode=WAL;"))
                conn.execute(text("""
                    UPDATE setting SET 
                    cron_interval=:interval, min_max_diff=:min_max_diff, min_usdt_limit=:min_usdt_limit, 
                    max_usdt_limit=:max_usdt_limit, min_execute_rate=:min_execute_rate, outlier_n=:outlier_n, 
                    outlier_percent=:outlier_percent, alert_threshold=:alert_threshold, scam_min_usdt=:scam_min_usdt, 
                    scam_history_usdt=:scam_history_usdt, scam_spike_percent=:scam_spike_percent, 
                    scam_spike_percent_tier2=:scam_spike_percent_tier2,
                    scam_exempt_volume=:scam_exempt_volume, scam_exempt_avg=:scam_exempt_avg, scam_exempt_z=:scam_exempt_z,
                    blacklist_countries=:blacklist_countries, whitelist_countries=:whitelist_countries 
                    WHERE id=1
                """), {
                    "interval": interval, "min_max_diff": min_max_diff, "min_usdt_limit": min_usdt_limit, 
                    "max_usdt_limit": max_usdt_limit, "min_execute_rate": min_execute_rate, "outlier_n": outlier_n, 
                    "outlier_percent": outlier_percent, "alert_threshold": alert_threshold, "scam_min_usdt": scam_min_usdt, 
                    "scam_history_usdt": scam_history_usdt, "scam_spike_percent": scam_spike_percent, 
                    "scam_spike_percent_tier2": scam_spike_percent_tier2,
                    "scam_exempt_volume": scam_exempt_volume, "scam_exempt_avg": scam_exempt_avg, "scam_exempt_z": scam_exempt_z,
                    "blacklist_countries": blacklist_str, "whitelist_countries": whitelist_str
                })
                conn.commit()
            break
        except Exception as e:
            if 'locked' in str(e).lower():
                time.sleep(1)
            else:
                break
                
    scheduler.reschedule_job('p2p_job', trigger='interval', minutes=interval)
    return redirect(url_for('main.settings_page'))

@main_bp.route('/refresh_wp', methods=['POST'])
def refresh_wp():
    wp_data = services.fetch_wp_market_config(force=True)
    if wp_data:
        wp_fiats = set([item['fiat'].upper().strip() for item in wp_data if item.get('fiat')])
        all_markets = Market.query.all()
        for m in all_markets:
            if m.currency in wp_fiats:
                m.is_auto = True
                m.is_active = True
            elif m.is_auto:
                m.is_auto = False
                
        existing_fiats = [m.currency for m in all_markets]
        for fiat in wp_fiats:
            if fiat not in existing_fiats:
                db.session.add(Market(currency=fiat, is_active=True, is_auto=True))
                
        db.session.commit()
    return redirect(url_for('main.settings_page'))