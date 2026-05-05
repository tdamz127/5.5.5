import json, time, hmac, hashlib, concurrent.futures, requests
from flask import request, jsonify, make_response, current_app, stream_with_context, Response, session
from sqlalchemy import text, cast, Float
from extensions import db
from models import P2PData, Setting, Market
import services
from constants import FIAT_COUNTRY_MAP
from p2p_core import fetch_and_calculate_for_group, process_and_track_pairs
from tasks import background_save_cron

from routes import main_bp

@main_bp.route('/api/get_pending_orders')
def api_get_pending_orders():
    group = request.args.get('group')
    try:
        with db.engine.connect() as conn:
            if not group or group.lower() == 'all':
                rows = conn.execute(text("SELECT data, updated_at FROM pending_cache")).fetchall()
                all_items, latest_update = [], 0
                for row in rows:
                    if row[0]: all_items.extend([i for i in json.loads(row[0]) if str(i.get('side')) == '0'])
                    if row[1] and row[1] > latest_update: latest_update = row[1]
                all_items.sort(key=lambda x: int(x.get('createDate', 0)), reverse=True)
                
                resp_data = {"status": "success", "data": {"items": all_items}, "updated_at": latest_update if latest_update > 0 else None, "total_orders": len(all_items), "fiat_tolerances": getattr(services, 'FIAT_TOLERANCES', {})}
            else:
                row = conn.execute(text("SELECT data, updated_at FROM pending_cache WHERE group_name=:g"), {"g": group}).fetchone()
                if row:
                    resp_data = {"status": "success", "data": {"items": [i for i in json.loads(row[0]) if str(i.get('side')) == '0']}, "updated_at": row[1], "fiat_tolerances": getattr(services, 'FIAT_TOLERANCES', {})}
                else:
                    resp_data = {"status": "success", "data": {"items": []}, "updated_at": None, "message": "Đang chờ Cronjob quét lần đầu...", "fiat_tolerances": getattr(services, 'FIAT_TOLERANCES', {})}
        
        response = make_response(jsonify(resp_data))
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response
    except Exception as e:
        response = make_response(jsonify({"status": "error", "message": str(e)}))
        response.headers['Access-Control-Allow-Origin'] = '*'
        return response

@main_bp.route('/api/get_pending_cron')
def get_pending_cron():
    with db.engine.connect() as conn:
        sec = conn.execute(text("SELECT cron_seconds FROM pending_config WHERE id=1")).scalar()
        acc_min = conn.execute(text("SELECT cron_minutes FROM accounts_config WHERE id=1")).scalar()
    return jsonify({"seconds": sec or 30, "acc_minutes": acc_min or 60})

@main_bp.route('/api/update_pending_cron', methods=['POST'])
def update_pending_cron():
    try:
        sec, acc_min = max(5, int(request.form.get('seconds', 30))), max(1, int(request.form.get('acc_minutes', 60)))
        import threading
        threading.Thread(target=background_save_cron, args=(sec, acc_min, current_app._get_current_object())).start()
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@main_bp.route('/api/get_groups')
def api_get_groups():
    groups, acc_up, pend_up = [], None, None
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT group_name FROM accounts_cache ORDER BY group_name ASC")).fetchall()
            if rows: groups = [r[0] for r in rows]
            acc_time = conn.execute(text("SELECT MAX(updated_at) FROM accounts_cache")).scalar()
            if acc_time: acc_up = acc_time
            pend_time = conn.execute(text("SELECT MAX(updated_at) FROM pending_cache")).scalar()
            if pend_time: pend_up = pend_time
    except: pass
    if not groups: groups = services.get_sheet_names()
    return jsonify({"status": "success", "groups": groups, "acc_updated_at": acc_up, "pending_updated_at": pend_up})

@main_bp.route('/api/get_accounts')
def api_get_accounts():
    group = request.args.get('group')
    if not group: return jsonify({"status": "error"})
    try:
        with db.engine.connect() as conn:
            row = conn.execute(text("SELECT accounts_data, updated_at FROM accounts_cache WHERE group_name=:g"), {"g": group}).fetchone()
        if row: return jsonify({"status": "success", "accounts": [{"id": acc.get('id',''), "email": acc.get('email','')} for acc in json.loads(row[0])], "updated_at": row[1]})
    except: pass
    accounts = services.get_accounts_by_sheet(group)
    return jsonify({"status": "success", "accounts": [{"id": acc['id'], "email": acc['email']} for acc in accounts], "updated_at": time.time()})

@main_bp.route('/api/force_pending_scan')
def api_force_pending_scan():
    group = request.args.get('group')
    if not group: return jsonify({"status": "error"})
    try:
        from tasks import app_instance
        _app = app_instance or current_app._get_current_object()
        with _app.app_context():
            items = fetch_and_calculate_for_group(group)
            curr_time = time.time()
            data_str = json.dumps(items)
            for _ in range(5):
                try:
                    with db.engine.connect() as conn:
                        exists = conn.execute(text("SELECT 1 FROM pending_cache WHERE group_name=:g"), {"g": group}).scalar()
                        if exists: conn.execute(text("UPDATE pending_cache SET data=:d, updated_at=:u WHERE group_name=:g"), {"g": group, "d": data_str, "u": curr_time})
                        else: conn.execute(text("INSERT INTO pending_cache (group_name, data, updated_at) VALUES (:g, :g, :u)"), {"g": group, "d": data_str, "u": curr_time})
                        conn.commit()
                    break
                except Exception as e:
                    if 'locked' in str(e).lower(): time.sleep(1)
                    else: break
            
            process_and_track_pairs()
            db.session.remove()
            
        buy_items = [i for i in items if str(i.get('side')) == '0']
        return jsonify({"status": "success", "data": {"items": buy_items}, "updated_at": curr_time})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@main_bp.route('/api/check_update')
def check_update():
    currency = request.args.get('currency')
    side = request.args.get('side')
    if not currency or not side: return jsonify({"timestamp": "empty"})
    record = P2PData.query.filter_by(currency=currency, side=side).first()
    return jsonify({"timestamp": record.timestamp if record else "empty"})

@main_bp.route('/api/prices')
def api_prices():
    wp_data = services.fetch_wp_market_config()
    setting = Setting.query.first()
    results = [services.get_optimal_price_data(row['fiat'], row['payments_active']) for row in wp_data if services.get_optimal_price_data(row['fiat'], row['payments_active'])]
    return jsonify({
        "status": "success",
        "timestamp": services.get_utc7_time_str(),
        "settings": {
            "min_max_diff": setting.min_max_diff if setting else 0, "min_usdt_limit": setting.min_usdt_limit if setting else 0,
            "max_usdt_limit": setting.max_usdt_limit if setting else 0, "min_execute_rate": setting.min_execute_rate if setting else 0,
            "outlier_n": setting.outlier_n if setting else 3, "outlier_percent": setting.outlier_percent if setting else 0.1,
            "alert_threshold": setting.alert_threshold if setting else 0.5
        },
        "data": results
    })

@main_bp.route('/api/extension_settings')
def api_extension_settings():
    try:
        setting = Setting.query.first()
        blacklist = [c.strip().upper() for c in setting.blacklist_countries.split(',')] if setting and setting.blacklist_countries else []
        whitelist = [c.strip().upper() for c in setting.whitelist_countries.split(',')] if setting and setting.whitelist_countries else []
        
        exempt_vol, exempt_avg, exempt_z = 50000.0, 500.0, 500000.0
        with db.engine.connect() as conn:
            try: exempt_vol = conn.execute(text("SELECT scam_exempt_volume FROM setting WHERE id=1")).scalar() or 50000.0
            except: pass
            try: exempt_avg = conn.execute(text("SELECT scam_exempt_avg FROM setting WHERE id=1")).scalar() or 500.0
            except: pass
            try: exempt_z = conn.execute(text("SELECT scam_exempt_z FROM setting WHERE id=1")).scalar() or 500000.0
            except: pass
            
        return jsonify({
            "status": "success",
            "scam_min_usdt": float(setting.scam_min_usdt) if setting and setting.scam_min_usdt is not None else 200.0,
            "scam_history_usdt": float(setting.scam_history_usdt) if setting and setting.scam_history_usdt is not None else 150.0,
            "scam_spike_percent": float(setting.scam_spike_percent) if setting and setting.scam_spike_percent is not None else 300.0,
            "scam_spike_percent_tier2": float(getattr(setting, 'scam_spike_percent_tier2', 1000.0)),
            "scam_exempt_volume": float(exempt_vol),
            "scam_exempt_avg": float(exempt_avg),
            "scam_exempt_z": float(exempt_z),
            "blacklist_countries": blacklist,
            "whitelist_countries": whitelist,
            "fiat_country_map": FIAT_COUNTRY_MAP
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@main_bp.route('/api/check_order_scam')
def check_order_scam():
    order_id = request.args.get('order_id')
    if not order_id: return jsonify({"is_scam": False})

    setting = Setting.query.first()
    blacklist = [c.strip().upper() for c in setting.blacklist_countries.split(',')] if setting and setting.blacklist_countries else []
    whitelist = [c.strip().upper() for c in setting.whitelist_countries.split(',')] if setting and setting.whitelist_countries else []

    def eval_pair_scam(b_kyc, s_kyc, fiat):
        info = FIAT_COUNTRY_MAP.get(fiat)
        valid_codes = info['codes'] if info else []

        b_bl = b_kyc.upper() in blacklist and b_kyc.upper() not in valid_codes
        s_bl = s_kyc.upper() in blacklist and s_kyc.upper() not in valid_codes

        if b_bl and s_bl: return True, "Quốc gia của đối tác cả 2 bên mua & bán đều nằm trong blacklist"
        elif b_bl: return True, "Quốc gia của đối tác đơn Mua nằm trong blacklist"
        elif s_bl: return True, "Quốc gia của đối tác đơn Bán nằm trong blacklist"

        b_wl, s_wl = b_kyc.upper() in whitelist, s_kyc.upper() in whitelist

        if b_kyc == s_kyc and b_kyc not in ['N/A', 'Lỗi', '']:
            if info and b_kyc.upper() not in valid_codes:
                if not b_wl and not s_wl: return True, "Quốc gia của đối tác cả 2 đơn mua & bán giống nhau và không phù hợp với tiền tệ"
        return False, ""

    try:
        with db.engine.connect() as conn:
            row = conn.execute(text("SELECT buy_data, sell_data FROM tracked_pairs WHERE buy_order_id=:oid OR sell_order_id=:oid"), {"oid": order_id}).fetchone()
            if row:
                buy_data, sell_data = json.loads(row[0]), json.loads(row[1])
                is_scam, reason = eval_pair_scam(buy_data.get('kycCountryCode', 'N/A'), sell_data.get('kycCountryCode', 'N/A'), buy_data.get('currencyId', '').upper())
                if is_scam: return jsonify({"is_scam": True, "reason": reason})
    except: pass

    all_items = []
    try:
        with db.engine.connect() as conn:
            for row in conn.execute(text("SELECT data FROM pending_cache")).fetchall():
                if row[0]: all_items.extend(json.loads(row[0]))
    except: pass

    current_order = next((item for item in all_items if str(item.get('id')) == order_id), None)
    if not current_order: return jsonify({"is_scam": False})

    fiat, kyc, side, amount = current_order.get('currencyId', '').upper(), current_order.get('kycCountryCode', 'N/A'), str(current_order.get('side')), float(current_order.get('amount', 0))
    info = FIAT_COUNTRY_MAP.get(fiat)
    valid_codes = info['codes'] if info else []

    if kyc.upper() not in valid_codes and kyc.upper() in blacklist:
        return jsonify({"is_scam": True, "reason": f"Quốc gia của đối tác đơn {'Mua' if side == '0' else 'Bán'} nằm trong blacklist"})

    tolerance = getattr(services, 'FIAT_TOLERANCES', {}).get(fiat, 0)
    opposite_side = '1' if side == '0' else '0'
    
    for item in all_items:
        if str(item.get('side')) == opposite_side and item.get('currencyId', '').upper() == fiat:
            if abs(amount - float(item.get('amount', 0))) <= tolerance:
                is_scam, reason = eval_pair_scam(kyc, item.get('kycCountryCode', 'N/A'), fiat) if side == '0' else eval_pair_scam(item.get('kycCountryCode', 'N/A'), kyc, fiat)
                if is_scam: return jsonify({"is_scam": True, "reason": reason})

    return jsonify({"is_scam": False})

@main_bp.route('/api/patch_old_orders')
def api_patch_old_orders():
    def generate():
        yield """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Vá dữ liệu siêu tốc</title>
        <style>body { background: #0d1117; color: #c9d1d9; font-family: Consolas, monospace; padding: 20px; } .success { color: #7ee787; } .error { color: #ffa198; } .warning { color: #d2a8ff; } .info { color: #8b949e; }</style></head><body>
        <h2 style="color: #58a6ff;">🚀 BẮT ĐẦU VÁ DỮ LIỆU TỔNG KHỐI LƯỢNG (ĐA LUỒNG - CHỐNG SPAM)</h2><div id="logs">"""
        
        with current_app._get_current_object().app_context():
            yield "<div class='info'>[1] Đang tải cấu hình chống lừa đảo...</div>\n"
            scam_settings = {"exempt_vol": 50000.0, "exempt_avg": 500.0, "exempt_z": 500000.0, "min_usdt": 200.0, "hist_usdt": 150.0, "spike_pct": 300.0, "spike_pct_tier2": 1000.0}
            try:
                setting_db = Setting.query.first()
                if setting_db:
                    if setting_db.scam_exempt_volume is not None: scam_settings["exempt_vol"] = float(setting_db.scam_exempt_volume)
                    if setting_db.scam_exempt_avg is not None: scam_settings["exempt_avg"] = float(setting_db.scam_exempt_avg)
                    if getattr(setting_db, 'scam_exempt_z', None) is not None: scam_settings["exempt_z"] = float(setting_db.scam_exempt_z)
                    if setting_db.scam_min_usdt is not None: scam_settings["min_usdt"] = float(setting_db.scam_min_usdt)
                    if setting_db.scam_history_usdt is not None: scam_settings["hist_usdt"] = float(setting_db.scam_history_usdt)
                    if setting_db.scam_spike_percent is not None: scam_settings["spike_pct"] = float(setting_db.scam_spike_percent)
                    if getattr(setting_db, 'scam_spike_percent_tier2', None) is not None: scam_settings["spike_pct_tier2"] = float(setting_db.scam_spike_percent_tier2)
            except: pass

            yield "<div class='info'>[2] Đang lấy danh sách API Key...</div>\n"
            accounts_dict = {}
            with db.engine.connect() as conn:
                for r in conn.execute(text("SELECT accounts_data FROM accounts_cache")).fetchall():
                    for a in json.loads(r[0]): accounts_dict[a.get('email')] = a

            yield "<div class='info'>[3] Đang tải các cặp đơn từ Database...</div>\n"
            pairs_to_update = [{"pair_id": pr[0], "buy_data": json.loads(pr[1]) if pr[1] else None, "sell_data": json.loads(pr[2]) if pr[2] else None} for pr in db.engine.connect().execute(text("SELECT pair_id, buy_data, sell_data FROM tracked_pairs WHERE (buy_data IS NOT NULL AND json_extract(buy_data, '$.stats_total_trade') IS NULL) OR (sell_data IS NOT NULL AND json_extract(sell_data, '$.stats_total_trade') IS NULL)")).fetchall()]

            yield f"<div class='info'>=> Tìm thấy {len(pairs_to_update)} cặp đơn. Tiến hành quét với 2 luồng (tránh bị Bybit block IP)...</div><hr>\n"

            def process_pair(pair):
                logs, is_updated = [], False
                for side_key in ['buy_data', 'sell_data']:
                    side_data = pair[side_key]
                    if not side_data: continue
                    if 'stats_total_trade' not in side_data or side_data.get('stats_total_trade', 0) == 0:
                        acc, target_uid, order_id = accounts_dict.get(side_data.get('account_name')), str(side_data.get('targetUserId', '')), str(side_data.get('id', ''))
                        if acc and target_uid and order_id:
                            api_key, api_secret = acc.get('api_key'), acc.get('api_secret')
                            url, payload_str, recv = services.BASE_URL + "/v5/p2p/user/order/personal/info", json.dumps({"originalUid": target_uid, "orderId": order_id}), "5000"
                            ts = str(int(time.time() * 1000))
                            sig = hmac.new(bytes(api_secret, "utf-8"), (ts + api_key + recv + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()
                            try:
                                res = requests.post(url, headers={'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': sig, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': recv, 'Content-Type': 'application/json'}, data=payload_str, proxies=getattr(services, 'PROXIES', None), timeout=10).json()
                                if str(res.get('retCode', res.get('ret_code'))) == "0":
                                    info = res.get('result', {})
                                    tt, tf, rt, rf = float(info.get('totalTradeAmount', 0)), int(info.get('totalFinishCount', 0)), float(info.get('recentTradeAmount', 0)), int(info.get('recentFinishCount', 0))
                                    avg_30, avg_tot, current_usdt = rt/rf if rf > 0 else 0, tt/tf if tf > 0 else 0, float(side_data.get('current_usdt', 0))
                                    warning = 0
                                    
                                    if str(side_data.get('side')) == '1' and current_usdt >= scam_settings['min_usdt']:
                                        if tt > scam_settings['exempt_z']: warning = 0
                                        elif tt > scam_settings['exempt_vol'] and avg_tot > scam_settings['exempt_avg']: warning = 0
                                        elif avg_30 < scam_settings['hist_usdt'] or avg_tot < scam_settings['hist_usdt']:
                                            base_avg = (avg_30 + avg_tot) / 2
                                            if current_usdt >= (base_avg * (scam_settings['spike_pct_tier2'] / 100.0)): warning = 2
                                            elif current_usdt >= (base_avg * (scam_settings['spike_pct'] / 100.0)): warning = 1
                                            
                                    side_data['stats_total_trade'], side_data['stats_avg_30d'], side_data['stats_avg_total'], side_data['stats_warning'] = tt, avg_30, avg_tot, warning
                                    is_updated = True
                                    logs.append(f"<div class='success'>✅ [OK] Đơn {order_id}: Lấy thành công! Tổng KL = {tt:,.0f} USDT</div>")
                                else: logs.append(f"<div class='error'>❌ [LỖI API] Đơn {order_id}: {res.get('retMsg', res.get('ret_msg', json.dumps(res, ensure_ascii=False)))}</div>")
                            except Exception as e: logs.append(f"<div class='error'>❌ [LỖI MẠNG] Đơn {order_id}: {str(e)}</div>")
                        else: logs.append(f"<div class='warning'>⚠️ [BỎ QUA] Đơn {order_id}: Thiếu API Key hoặc Target UID</div>")
                    time.sleep(0.5) 
                return pair, logs, is_updated

            updated_count = 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                futures = {executor.submit(process_pair, p): p for p in pairs_to_update}
                for future in concurrent.futures.as_completed(futures):
                    pair, logs, is_updated = future.result()
                    if logs:
                        for log in logs: yield log + "<script>window.scrollTo(0, document.body.scrollHeight);</script>\n"
                    if is_updated:
                        for _ in range(5):
                            try:
                                with db.engine.connect() as conn:
                                    conn.execute(text("UPDATE tracked_pairs SET buy_data=:b, sell_data=:s WHERE pair_id=:pid"), {"b": json.dumps(pair['buy_data']) if pair['buy_data'] else None, "s": json.dumps(pair['sell_data']) if pair['sell_data'] else None, "pid": pair['pair_id']})
                                    conn.commit()
                                updated_count += 1
                                break
                            except Exception as e:
                                if 'locked' in str(e).lower(): time.sleep(0.5)
                                else: break
            
            yield f"<hr><h3>🎉 HOÀN TẤT! Đã cập nhật thành công {updated_count} cặp đơn.</h3><a href='/all_pending'>👉 CLICK VÀO ĐÂY ĐỂ QUAY LẠI TRANG QUẢN LÝ ĐƠN</a></div></body></html>"

    return Response(stream_with_context(generate()), mimetype='text/html')

def get_last_sync_time_from_db():
    from sqlalchemy import text
    from extensions import db
    try:
        with db.engine.connect() as conn:
            row = conn.execute(text("SELECT flag_value FROM app_system_flags WHERE flag_name='last_accounts_sync'")).fetchone()
            if row: return str(row[0])
    except Exception as e:
        err_msg = str(e).lower()
        if "no such table" not in err_msg and "locked" not in err_msg:
            print(f"[Đọc DB Lỗi] Không lấy được thời gian từ DB: {str(e)}")
    return "Chưa đồng bộ (Hoặc đang lấy dữ liệu...)"

@main_bp.route('/api/get_bb_sp_groups')
def api_get_bb_sp_groups():
    import services 
    try:
        groups = services.get_all_sheets_bb_and_sp(force=False)
        return jsonify({"status": "success", "groups": groups, "last_sync": get_last_sync_time_from_db()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})

@main_bp.route('/api/force_sync_accounts')
def api_force_sync_accounts():
    import services
    try:
        groups = services.force_update_all_accounts()
        return jsonify({"status": "success", "groups": groups, "last_sync": get_last_sync_time_from_db()})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})


@main_bp.route('/api/fetch_group_ads')
def api_fetch_group_ads():
    try:
        from flask import request
        from services import get_accounts_by_sheet, fetch_personal_ads
        from payment_methods import PAYMENT_METHODS
        import concurrent.futures

        group = request.args.get('group')
        if not group:
            return jsonify({"status": "error", "message": "Thiếu tên nhóm (group)"})

        allowed_groups = session.get('allowed_groups')
        if allowed_groups is not None and group.lower() not in allowed_groups:
            return jsonify({"status": "error", "message": f"❌ Bạn không có quyền truy cập nhóm {group.upper()}!"}), 403

        print(f"\n[API /fetch_group_ads] BẮT ĐẦU QUÉT QUẢNG CÁO NHÓM: {group}")
        
        accounts = get_accounts_by_sheet(group)
        print(f"[API /fetch_group_ads] Tìm thấy {len(accounts)} tài khoản trong nhóm {group}.")
        
        all_accounts = []
        account_emails = [] 
        for acc in accounts:
            acc['group_name'] = group
            all_accounts.append(acc)
            account_emails.append(acc.get('email', 'Unknown'))

        all_ads = []

        def process_account_ads(acc):
            ads = fetch_personal_ads(acc['api_key'], acc['api_secret'], acc.get('email', 'Unknown'))
            if ads:
                for ad in ads:
                    ad['account_email'] = acc.get('email', 'Unknown')
                    ad['group'] = acc['group_name']
                    
                    raw_payments = ad.get('payments', [])
                    mapped = [PAYMENT_METHODS.get(str(p), str(p)) for p in raw_payments]
                    ad['mapped_payments_str'] = ", ".join(mapped) if mapped else "Bank Transfer"
                return ads
            return []

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(process_account_ads, acc) for acc in all_accounts]
            for future in concurrent.futures.as_completed(futures):
                try:
                    result = future.result()
                    if result:
                        all_ads.extend(result)
                except Exception as e:
                    print(f"[API /fetch_group_ads] Lỗi xử lý luồng: {str(e)}")
        
        all_ads.sort(key=lambda x: (x.get('status', 20)), reverse=True)
        print(f"[API /fetch_group_ads] HOÀN TẤT NHÓM {group}! Gom được: {len(all_ads)} Ads\n")

        return jsonify({
            "status": "success", 
            "total_ads": len(all_ads), 
            "total_accounts": len(account_emails),
            "account_emails": account_emails,
            "ads": all_ads
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})


@main_bp.route('/api/get_ad_info', methods=['POST'])
def api_get_ad_info():
    try:
        from flask import request
        import json, time, hmac, hashlib, requests
        from sqlalchemy import text
        from extensions import db
        import services

        data = request.json
        item_id = data.get('itemId')
        email = data.get('email')

        target_acc = None
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT accounts_data FROM accounts_cache")).fetchall()
            for r in rows:
                if not r[0]: continue
                accounts = json.loads(r[0])
                for acc in accounts:
                    if acc.get('email') == email:
                        target_acc = acc
                        break
                if target_acc: break

        if not target_acc:
            return jsonify({"ret_code": 1, "ret_msg": "Không tìm thấy API Key của tài khoản này trong Cache."})

        api_key = target_acc.get('api_key')
        api_secret = target_acc.get('api_secret')

        url = services.BASE_URL + "/v5/p2p/item/info"
        payload_str = json.dumps({"itemId": str(item_id)})
        recv = "5000"
        ts = str(int(time.time() * 1000))
        sig = hmac.new(bytes(api_secret, "utf-8"), (ts + api_key + recv + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()

        headers = {
            'X-BAPI-API-KEY': api_key,
            'X-BAPI-SIGN': sig,
            'X-BAPI-TIMESTAMP': ts,
            'X-BAPI-RECV-WINDOW': recv,
            'Content-Type': 'application/json'
        }

        res = requests.post(url, headers=headers, data=payload_str, proxies=getattr(services, 'PROXIES', None), timeout=10).json()
        return jsonify(res)
    except Exception as e:
        return jsonify({"ret_code": -1, "ret_msg": str(e)})

@main_bp.route('/api/update_ad_info', methods=['POST'])
def api_update_ad_info():
    try:
        from flask import request
        import json, time, hmac, hashlib, requests
        from sqlalchemy import text
        from extensions import db
        import services

        data = request.json
        email = data.get('email')
        payload = data.get('payload')

        print(f"\n[AUTO UPDATE] Bắt đầu sửa Ads {payload.get('id')} của {email} | Giá mới: {payload.get('price')}")

        target_acc = None
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT accounts_data FROM accounts_cache")).fetchall()
            for r in rows:
                if not r[0]: continue
                accounts = json.loads(r[0])
                for acc in accounts:
                    if acc.get('email') == email:
                        target_acc = acc
                        break
                if target_acc: break

        if not target_acc:
            print(f"[AUTO UPDATE] ❌ LỖI: Không tìm thấy API Key của {email} trong cache.")
            return jsonify({"ret_code": 1, "ret_msg": "Không tìm thấy API Key của tài khoản này trong Cache."})

        api_key = target_acc.get('api_key')
        api_secret = target_acc.get('api_secret')

        url = services.BASE_URL + "/v5/p2p/item/update"
        payload_str = json.dumps(payload)
        recv = "5000"
        ts = str(int(time.time() * 1000))
        sig = hmac.new(bytes(api_secret, "utf-8"), (ts + api_key + recv + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()

        headers = {
            'X-BAPI-API-KEY': api_key,
            'X-BAPI-SIGN': sig,
            'X-BAPI-TIMESTAMP': ts,
            'X-BAPI-RECV-WINDOW': recv,
            'Content-Type': 'application/json'
        }

        res = requests.post(url, headers=headers, data=payload_str, proxies=getattr(services, 'PROXIES', None), timeout=10).json()
        print(f"[AUTO UPDATE] KẾT QUẢ TỪ BYBIT: {res}")
        return jsonify(res)
    except Exception as e:
        print(f"[AUTO UPDATE] ❌ NGOẠI LỆ PYTHON: {str(e)}")
        return jsonify({"ret_code": -1, "ret_msg": str(e)})