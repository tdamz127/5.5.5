import time
import datetime
import threading
import json
from flask import render_template, request, jsonify, redirect, url_for
from sqlalchemy import text
from extensions import db
from models import Setting
import services
from routes import main_bp
from auto_ads_utils import get_auto_ads_conn

@main_bp.route('/auto_ads')
def auto_ads_page():
    group_name = "bb10" 
    
    try:
        with get_auto_ads_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS account_roles (email TEXT PRIMARY KEY, role TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS auto_ads_accounts (group_name TEXT PRIMARY KEY, accounts_json TEXT, updated_at REAL)")
            conn.commit()
    except Exception as e:
        print("Lỗi tạo bảng auto_ads:", e)

    current_time = time.time()
    accounts = []
    last_updated = 0
    
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT accounts_json, updated_at FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
                last_updated = float(row[1])
    except: pass
    
    if not accounts or (current_time - last_updated > 3600):
        def fetch_background():
            try:
                fetched = services.get_accounts_by_sheet(group_name)
                if fetched:
                    with get_auto_ads_conn() as conn:
                        conn.execute("INSERT OR REPLACE INTO auto_ads_accounts (group_name, accounts_json, updated_at) VALUES (?, ?, ?)", 
                                     (group_name, json.dumps(fetched), time.time()))
                        conn.commit()
            except Exception as e:
                print("Lỗi update background auto_ads:", e)
                
        threading.Thread(target=fetch_background).start()
        
        if not accounts:
            try:
                with db.engine.connect() as conn:
                    row = conn.execute(text("SELECT accounts_data FROM accounts_cache WHERE group_name=:g"), {"g": group_name}).fetchone()
                    if row and row[0]:
                        accounts = json.loads(row[0])
            except: pass
            
    updated_time_str = "Đang lấy dữ liệu ngầm..."
    if last_updated > 0:
        utc7_time = datetime.datetime.utcfromtimestamp(last_updated) + datetime.timedelta(hours=7)
        updated_time_str = utc7_time.strftime('%d/%m/%Y %H:%M:%S')
        
    roles = {}
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT email, role FROM account_roles")
            for r in cursor.fetchall():
                roles[r[0]] = r[1]
    except: pass
    
    for acc in accounts:
        acc['role'] = roles.get(acc.get('email', ''), 'none')
        
    setting = Setting.query.first()
    cron_interval = setting.cron_interval if setting else 5
        
    return render_template('auto_ads.html', accounts=accounts, group_name=group_name, updated_time_str=updated_time_str, cron_interval=cron_interval)

@main_bp.route('/refresh_auto_ads_ajax', methods=['POST'])
def refresh_auto_ads_ajax():
    group_name = "bb10"
    accounts = services.get_accounts_by_sheet(group_name, force=True)
    
    if accounts:
        current_time = time.time()
        saved = False
        error_detail = ""
        
        for _ in range(5):
            try:
                with get_auto_ads_conn() as conn:
                    conn.execute("CREATE TABLE IF NOT EXISTS auto_ads_accounts (group_name TEXT PRIMARY KEY, accounts_json TEXT, updated_at REAL)")
                    conn.execute("INSERT OR REPLACE INTO auto_ads_accounts (group_name, accounts_json, updated_at) VALUES (?, ?, ?)", 
                                 (group_name, json.dumps(accounts), current_time))
                    conn.commit()
                saved = True
                break
            except Exception as e:
                error_detail = str(e)
                if 'locked' in error_detail.lower():
                    time.sleep(0.5)
                else:
                    break

        if not saved:
            return jsonify({"status": "error", "message": f"DB bị khóa (riêng lẻ): {error_detail}"})

        roles = {}
        try:
            with get_auto_ads_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT email, role FROM account_roles")
                for r in cursor.fetchall():
                    roles[r[0]] = r[1]
        except: pass
        
        utc7_time = datetime.datetime.utcfromtimestamp(current_time) + datetime.timedelta(hours=7)
        updated_time_str = utc7_time.strftime('%d/%m/%Y %H:%M:%S')

        html_rows = '<div class="row g-3">'
        for i, acc in enumerate(accounts):
            role = roles.get(acc.get('email', ''), 'none')
            html_rows += f"""
            <div class="col-12 col-md-6 col-lg-4 col-xl-3">
                <div class="card acc-card border border-light-subtle shadow-sm h-100 bg-white">
                    <div class="card-body p-3 text-center">
                        <h6 class="fw-bold text-dark mb-3">{acc['email']}</h6>
                        <div class="btn-group btn-group-sm w-100 shadow-sm" role="group">
                            <input type="radio" class="btn-check" name="role_{acc['email']}" id="role_buy_{i + 1}" value="buy" {'checked' if role == 'buy' else ''}>
                            <label class="btn btn-outline-success fw-bold" for="role_buy_{i + 1}">Mua</label>
                            
                            <input type="radio" class="btn-check" name="role_{acc['email']}" id="role_sell_{i + 1}" value="sell" {'checked' if role == 'sell' else ''}>
                            <label class="btn btn-outline-danger fw-bold" for="role_sell_{i + 1}">Bán</label>
                            
                            <input type="radio" class="btn-check" name="role_{acc['email']}" id="role_none_{i + 1}" value="none" {'checked' if role == 'none' else ''}>
                            <label class="btn btn-outline-secondary fw-bold" for="role_none_{i + 1}">Trống</label>
                        </div>
                    </div>
                </div>
            </div>
            """
        html_rows += '</div>'

        return jsonify({
            "status": "success",
            "updated_time_str": updated_time_str,
            "html": html_rows
        })
    else:
        return jsonify({"status": "error", "message": "Lỗi lấy dữ liệu từ Google Sheets"})

@main_bp.route('/update_account_roles', methods=['POST'])
def update_account_roles():
    try:
        with get_auto_ads_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS account_roles (email TEXT PRIMARY KEY, role TEXT)")
            for key, val in request.form.items():
                if key.startswith('role_'):
                    email = key.replace('role_', '')
                    conn.execute("INSERT OR REPLACE INTO account_roles (email, role) VALUES (?, ?)", (email, val))
            conn.commit()
    except Exception as e:
        print("Lỗi lưu account roles:", e)
        
    return redirect(url_for('main.auto_ads_page'))