import time
import json
import random
import hmac
import hashlib
import requests
import concurrent.futures
from flask import request, jsonify
from sqlalchemy import text
from extensions import db
import services
from routes import main_bp
from auto_ads_utils import get_auto_ads_conn, fmt_num, ORDER_STATUS_MAP

# ==========================================
# HÀM GHI LOG ĐỂ DEBUG LỖI TRỐNG TÀI KHOẢN
# ==========================================
def debug_log(msg):
    try:
        with open('debug_orders.txt', 'a', encoding='utf-8') as f:
            time_str = time.strftime('%Y-%m-%d %H:%M:%S')
            f.write(f"[{time_str}] {msg}\n")
    except:
        pass

# ==========================================
# HÀM GHI LOG RA GIAO DIỆN (KHUNG AUTO SỬA GIÁ)
# ==========================================
def ui_log(msg):
    try:
        log_file_path = 'auto_ads.log' 
        with open(log_file_path, 'a', encoding='utf-8') as f:
            time_str = time.strftime('%Y-%m-%d %H:%M:%S')
            f.write(f"[{time_str}] {msg}\n")
    except:
        pass

@main_bp.route('/toggle_auto_create_ajax', methods=['POST'])
def toggle_auto_create_ajax():
    data = request.json
    config_key = data.get('config_key')
    is_enabled = data.get('is_enabled', False)
    
    if not config_key:
        return jsonify({'status': 'error', 'message': 'Thiếu tham số config_key'})
        
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("CREATE TABLE IF NOT EXISTS ad_settings (config_key TEXT PRIMARY KEY, data TEXT)")
            cursor.execute("SELECT data FROM ad_settings WHERE config_key=?", (config_key,))
            row = cursor.fetchone()
            if row:
                settings = json.loads(row[0])
            else:
                settings = {}
                
            settings['auto_create'] = is_enabled
            cursor.execute("INSERT OR REPLACE INTO ad_settings (config_key, data) VALUES (?, ?)", (config_key, json.dumps(settings)))
            conn.commit()
        
        status_str = "BẬT" if is_enabled else "TẮT"
        ui_log(f"👉 Người dùng đã {status_str} auto Sửa Giá cho cấu hình: {config_key}")
        return jsonify({'status': 'success'})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})

# ==========================================
# BỔ SUNG ROUTE LƯU SỐ PHÚT CHU KỲ ĐỘC LẬP
# ==========================================
@main_bp.route('/update_auto_interval_ajax', methods=['POST'])
def update_auto_interval_ajax():
    data = request.json
    config_key = data.get('config_key')
    interval = data.get('interval', 5)
    
    if not config_key:
        return jsonify({'status': 'error', 'message': 'Thiếu tham số config_key'})
        
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("CREATE TABLE IF NOT EXISTS ad_settings (config_key TEXT PRIMARY KEY, data TEXT)")
            cursor.execute("SELECT data FROM ad_settings WHERE config_key=?", (config_key,))
            row = cursor.fetchone()
            settings = json.loads(row[0]) if row else {}
                
            settings['auto_interval'] = interval
            cursor.execute("INSERT OR REPLACE INTO ad_settings (config_key, data) VALUES (?, ?)", (config_key, json.dumps(settings)))
            conn.commit()
        
        ui_log(f"⏳ Đã cập nhật chu kỳ Sửa Giá của {config_key} thành {interval} phút")
        return jsonify({'status': 'success'})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})

@main_bp.route('/save_ad_settings_ajax', methods=['POST'])
def save_ad_settings_ajax():
    data = request.json
    config_key = data.get('config_key')
    settings = data.get('settings')
    
    if not config_key or not settings:
        return jsonify({'status': 'error', 'message': 'Thiếu dữ liệu!'})

    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("CREATE TABLE IF NOT EXISTS ad_settings (config_key TEXT PRIMARY KEY, data TEXT)")
            
            cursor.execute("SELECT data FROM ad_settings WHERE config_key=?", (config_key,))
            row = cursor.fetchone()
            if row:
                old_settings = json.loads(row[0])
                settings['auto_create'] = old_settings.get('auto_create', False)
                settings['auto_interval'] = old_settings.get('auto_interval', 5)
                
            cursor.execute("INSERT OR REPLACE INTO ad_settings (config_key, data) VALUES (?, ?)", (config_key, json.dumps(settings)))
            conn.commit()
        return jsonify({'status': 'success', 'message': 'Đã lưu cấu hình!'})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})

@main_bp.route('/create_p2p_ad_ajax', methods=['POST'])
def create_p2p_ad_ajax():
    data = request.json
    fiat = data.get('fiat', '').upper()
    price_str = str(data.get('price', '0')).strip()
    payments = data.get('payments', [])
    pending_usdt = float(data.get('pending_usdt', 0))
    group_name = "bb10"
    
    try:
        from payment_methods import PAYMENT_METHODS
    except:
        PAYMENT_METHODS = {}
        
    reversed_payments = {str(v).strip(): str(k) for k, v in PAYMENT_METHODS.items()}
    
    target_payment_types = [reversed_payments.get(p.strip(), p) for p in payments][:5]
    if not target_payment_types:
        return jsonify({'status': 'error', 'logs': ['❌ Không tìm thấy loại Phương thức thanh toán từ cấu hình WP!']})

    buy_emails = []
    accounts = []
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT email FROM account_roles WHERE role='buy'")
            buy_emails = [r[0] for r in cursor.fetchall()]
            
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
    except Exception as e: pass
    
    valid_accs = [acc for acc in accounts if acc['email'] in buy_emails]
    if not valid_accs:
        return jsonify({'status': 'error', 'logs': ['❌ Không có tài khoản nào được gán nhãn MUA!']})

    random.shuffle(valid_accs)
    
    def get_user_payment_ids(api_key, api_secret):
        url = services.BASE_URL + "/v5/p2p/user/payment/list"
        timestamp = str(int(time.time() * 1000))
        recv_window = "5000"
        payload_str = "{}"
        param_str = timestamp + api_key + recv_window + payload_str
        signature = hmac.new(bytes(api_secret, "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
        
        headers = { 'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': signature, 'X-BAPI-TIMESTAMP': timestamp, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json' }
        try:
            res = requests.post(url, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=15).json()
            if str(res.get("retCode", res.get("ret_code"))) == "0":
                return res.get("result", [])
        except: pass
        return []

    config_key = f"{fiat}_{'-'.join(sorted(payments))}"
    user_settings = {
        "qty_usdt": "2000", "min_usdt": "50", "max_usdt": "2000", "remark": "",
        "tradingPreferenceSet": {
            "hasUnPostAd": "0", "hasRegisterTime": "0", "registerTimeThreshold": "15", "orderFinishNumberDay30": "5",
            "completeRateDay30": "50", "hasOrderFinishNumberDay30": "0", "hasCompleteRateDay30": "0"
        }
    }
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT data FROM ad_settings WHERE config_key=?", (config_key,))
            row = cursor.fetchone()
            if row:
                user_settings.update(json.loads(row[0]))
    except Exception as e: pass

    user_settings['paymentPeriod'] = "30"
    if 'tradingPreferenceSet' not in user_settings:
        user_settings['tradingPreferenceSet'] = {}
    user_settings['tradingPreferenceSet']['isKyc'] = "1"
    user_settings['tradingPreferenceSet']['isEmail'] = "1"
    user_settings['tradingPreferenceSet']['isMobile'] = "1"
    user_settings['tradingPreferenceSet'].pop('nationalLimit', None)

    max_usdt_configured = float(user_settings.get('qty_usdt', 2000))
    final_qty = max_usdt_configured - pending_usdt
    if final_qty <= 0:
        return jsonify({'status': 'error', 'logs': [f'⚠️ Tổng Pending đã vượt Số lượng ({max_usdt_configured} USDT). Bỏ qua tạo!']})
        
    qty_str = str(final_qty)
    try: min_usdt = float(user_settings.get('min_usdt', 50))
    except: min_usdt = 50.0
    try: max_usdt = float(user_settings.get('max_usdt', 2000))
    except: max_usdt = 2000.0

    process_logs = []
    created_successfully = False
    
    total_accs = len(valid_accs)

    for idx, acc in enumerate(valid_accs):
        is_last_acc = (idx == total_accs - 1)
        
        user_payments = get_user_payment_ids(acc['api_key'], acc['api_secret'])
        actual_payment_ids = []
        found_types = set()
        
        for up in user_payments:
            ptype = str(up.get('paymentType'))
            if ptype in target_payment_types and ptype not in found_types: 
                actual_payment_ids.append(str(up.get('id')))
                found_types.add(ptype)
                
        missing_types = [t for t in target_payment_types if t not in found_types]
        
        if missing_types:
            missing_names = [PAYMENT_METHODS.get(t, t) for t in missing_types]
            msg_miss = f"⚠️ Acc {acc['email']} thiếu PTTT: {', '.join(missing_names)}"
            if not is_last_acc:
                msg_miss += " -> Đang đổi acc..."
            process_logs.append(msg_miss)
            continue 

        price_val = float(price_str)
        min_amt = price_val * min_usdt
        max_amt = price_val * max_usdt
        
        if '.' in price_str:
            decimals = len(price_str.split('.')[1])
            min_amt_str = f"{min_amt:.{decimals}f}"
            max_amt_str = f"{max_amt:.{decimals}f}"
        else:
            min_amt_str = str(int(round(min_amt)))
            max_amt_str = str(int(round(max_amt)))

        url_create = services.BASE_URL + "/v5/p2p/item/create"
        timestamp = str(int(time.time() * 1000))
        recv_window = "5000"
        
        payload = {
            "tokenId": "USDT", "currencyId": fiat, "side": "0", "priceType": "0", "premium": "0", 
            "price": price_str, "minAmount": min_amt_str, "maxAmount": max_amt_str, 
            "remark": str(user_settings.get('remark', '')), "quantity": qty_str, 
            "paymentPeriod": "30", "itemType": "ORIGIN", "paymentIds": actual_payment_ids, 
            "tradingPreferenceSet": user_settings.get('tradingPreferenceSet', {})
        }
        
        payload_str = json.dumps(payload)
        param_str = timestamp + acc['api_key'] + recv_window + payload_str
        signature = hmac.new(bytes(acc['api_secret'], "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
        
        headers = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': signature, 'X-BAPI-TIMESTAMP': timestamp, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json' }
        
        try:
            res = requests.post(url_create, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=15)
            data_res = res.json()
            if str(data_res.get("retCode", data_res.get("ret_code"))) == "0":
                item_id = data_res.get("result", {}).get("itemId", "")
                success_msg = f"✅ Acc {acc['email']} đăng QC {fiat} thành công! (ID: {item_id})"
                process_logs.append(success_msg)
                ui_log(success_msg)
                
                created_successfully = True
                break 
            else:
                err_msg = data_res.get('ret_msg') or data_res.get('retMsg') or str(data_res)
                fail_msg = f"❌ Lỗi {fiat} (Acc {acc['email']}): {err_msg}"
                if not is_last_acc:
                    fail_msg += " -> Đang đổi acc..."
                process_logs.append(fail_msg)
                ui_log(fail_msg)
                continue 
                
        except Exception as e:
            fail_msg = f"❌ Ngoại lệ mạng (Acc {acc['email']}): {str(e)}"
            if not is_last_acc:
                fail_msg += " -> Đang đổi acc..."
            process_logs.append(fail_msg)
            ui_log(fail_msg)
            continue 

    if created_successfully:
        return jsonify({'status': 'success', 'logs': process_logs})

    if not process_logs:
        process_logs.append("⚠️ TẤT CẢ TÀI KHOẢN MUA ĐỀU THIẾU PTTT NÀY!")
        
    return jsonify({'status': 'error', 'logs': process_logs})
    
@main_bp.route('/remove_p2p_ad_ajax', methods=['POST'])
def remove_p2p_ad_ajax():
    data = request.json
    item_id = data.get('item_id')
    email = data.get('email')
    group_name = "bb10"
    
    if not item_id or not email:
        return jsonify({'status': 'error', 'message': 'Thiếu ID quảng cáo hoặc email!'})
        
    accounts = []
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
    except Exception as e: pass
    
    target_acc = next((acc for acc in accounts if acc['email'] == email), None)
    if not target_acc:
        return jsonify({'status': 'error', 'message': 'Không tìm thấy cấu hình tài khoản!'})
        
    url_cancel = services.BASE_URL + "/v5/p2p/item/cancel"
    timestamp = str(int(time.time() * 1000))
    recv_window = "5000"
    payload_str = json.dumps({"itemId": str(item_id)})
    
    param_str = timestamp + target_acc['api_key'] + recv_window + payload_str
    signature = hmac.new(bytes(target_acc['api_secret'], "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
    
    headers = {
        'X-BAPI-API-KEY': target_acc['api_key'], 
        'X-BAPI-SIGN': signature,
        'X-BAPI-TIMESTAMP': timestamp, 
        'X-BAPI-RECV-WINDOW': recv_window,
        'Content-Type': 'application/json'
    }
    
    try:
        res = requests.post(url_cancel, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=15).json()
        if str(res.get("retCode", res.get("ret_code"))) == "0":
            ui_log(f"🗑️ Đã xóa thủ công QC ID {item_id} trên acc {email}")
            return jsonify({'status': 'success', 'message': 'Đã xóa'})
        else:
            err_msg = res.get('ret_msg') or res.get('retMsg') or str(res)
            return jsonify({'status': 'error', 'message': err_msg})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})

@main_bp.route('/api/bulk_remove_ads_ajax', methods=['POST'])
def bulk_remove_ads_ajax():
    data = request.json.get('targets', [])
    if not data:
        return jsonify({'status': 'success'})
        
    group_name = "bb10"
    accounts = []
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
    except Exception as e: pass

    def process_cancel(item):
        ad_id = item.get('adId')
        email = item.get('email')
        target_acc = next((acc for acc in accounts if acc['email'] == email), None)
        if not target_acc:
            return {'status': 'error', 'adId': ad_id, 'message': 'Không tìm thấy API Key'}
            
        url_cancel = services.BASE_URL + "/v5/p2p/item/cancel"
        ts = str(int(time.time() * 1000))
        payload_str = json.dumps({"itemId": str(ad_id)})
        sig = hmac.new(bytes(target_acc['api_secret'], "utf-8"), (ts + target_acc['api_key'] + "5000" + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()
        headers = { 'X-BAPI-API-KEY': target_acc['api_key'], 'X-BAPI-SIGN': sig, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
        
        try:
            res = requests.post(url_cancel, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=10).json()
            if str(res.get("retCode", res.get("ret_code"))) == "0":
                ui_log(f"🗑️ Tự động XÓA QC {ad_id} thành công trên acc {email}")
                return {'status': 'success', 'adId': ad_id}
            else:
                err_msg = res.get('ret_msg') or res.get('retMsg') or str(res)
                ui_log(f"❌ Lỗi tự động XÓA QC {ad_id} trên acc {email}: {err_msg}")
                return {'status': 'error', 'adId': ad_id, 'message': err_msg}
        except Exception as e:
            return {'status': 'error', 'adId': ad_id, 'message': str(e)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(process_cancel, data))
        
    return jsonify({'status': 'success', 'results': results})
@main_bp.route('/api/bulk_update_ads', methods=['POST'])
def bulk_update_ads_ajax():
    data = request.json.get('updates', [])
    group_name = "bb10"
    
    accounts = []
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
    except: pass
    
    def process_single_update(item):
        ad_id = item.get('adId')
        email = item.get('email')
        new_price = item.get('newPrice')
        new_qty = item.get('newQty')
        fiat = item.get('fiat')
        
        target_acc = next((acc for acc in accounts if acc['email'] == email), None)
        if not target_acc:
            return {'status': 'error', 'adId': ad_id, 'email': email, 'message': 'Không tìm thấy API Key'}
            
        try:
            url_info = services.BASE_URL + "/v5/p2p/item/info"
            ts = str(int(time.time() * 1000))
            payload_info = json.dumps({"itemId": str(ad_id)})
            sig_info = hmac.new(bytes(target_acc['api_secret'], "utf-8"), (ts + target_acc['api_key'] + "5000" + payload_info).encode("utf-8"), hashlib.sha256).hexdigest()
            headers_info = { 'X-BAPI-API-KEY': target_acc['api_key'], 'X-BAPI-SIGN': sig_info, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
            
            res_info = requests.post(url_info, headers=headers_info, data=payload_info, proxies=services.PROXIES, timeout=10).json()
            
            if str(res_info.get("retCode", res_info.get("ret_code"))) == "0":
                d = res_info.get("result", {})
                
                currency_scale = 2
                if 'symbolInfo' in d and 'currency' in d['symbolInfo'] and 'scale' in d['symbolInfo']['currency']:
                    currency_scale = d['symbolInfo']['currency']['scale']
                elif '.' in str(d.get('price', '')):
                    currency_scale = len(str(d['price']).split('.')[1])
                final_new_price_str = f"{float(new_price):.{currency_scale}f}"
                
                pIds = ["-1"]
                if d.get('paymentTerms'): pIds = [str(t['id']) for t in d['paymentTerms']]
                elif d.get('payments'): pIds = [str(p) for p in d['payments']]
                
                pref = d.get('tradingPreferenceSet', {})
                payload_update = {
                    "id": str(d['id']), "actionType": "MODIFY", "priceType": str(d.get('priceType', '0')),
                    "premium": str(d.get('premium', '')), "price": final_new_price_str,
                    "minAmount": str(d.get('minAmount', '')), "maxAmount": str(d.get('maxAmount', '')),
                    "remark": d.get('remark', ''), "paymentIds": pIds, "quantity": str(new_qty),
                    "paymentPeriod": str(d.get('paymentPeriod', '15')),
                    "tradingPreferenceSet": {
                        "isKyc": str(pref.get('isKyc', 0)), "isEmail": str(pref.get('isEmail', 0)),
                        "isMobile": str(pref.get('isMobile', 0)), "hasUnPostAd": str(pref.get('hasUnPostAd', 0)),
                        "hasRegisterTime": str(pref.get('hasRegisterTime', 0)), "registerTimeThreshold": str(pref.get('registerTimeThreshold', 0)),
                        "hasOrderFinishNumberDay30": str(pref.get('hasOrderFinishNumberDay30', 0)), "orderFinishNumberDay30": str(pref.get('orderFinishNumberDay30', 0)),
                        "hasCompleteRateDay30": str(pref.get('hasCompleteRateDay30', 0)), "completeRateDay30": str(pref.get('completeRateDay30', 0)),
                        "hasNationalLimit": str(pref.get('hasNationalLimit', 0)), "nationalLimit": pref.get('nationalLimit', '')
                    }
                }
                
                url_update = services.BASE_URL + "/v5/p2p/item/update"
                ts2 = str(int(time.time() * 1000))
                payload_str = json.dumps(payload_update)
                sig_update = hmac.new(bytes(target_acc['api_secret'], "utf-8"), (ts2 + target_acc['api_key'] + "5000" + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()
                headers_update = { 'X-BAPI-API-KEY': target_acc['api_key'], 'X-BAPI-SIGN': sig_update, 'X-BAPI-TIMESTAMP': ts2, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
                
                res_update = requests.post(url_update, headers=headers_update, data=payload_str, proxies=services.PROXIES, timeout=10).json()
                
                if str(res_update.get("retCode", res_update.get("ret_code"))) == "0":
                    ui_log(f"🔄 Tự động SỬA QC {ad_id} ({fiat}) thành công. Giá mới: {final_new_price_str}")
                    return {'status': 'success', 'adId': ad_id, 'email': email, 'newPriceStr': final_new_price_str, 'newQty': new_qty, 'fiat': fiat}
                else:
                    err_msg = res_update.get('ret_msg') or res_update.get('retMsg') or str(res_update)
                    ui_log(f"❌ Lỗi SỬA QC {ad_id} ({fiat}): {err_msg}")
                    return {'status': 'error', 'adId': ad_id, 'email': email, 'message': err_msg}
            else:
                info_err_msg = res_info.get('ret_msg') or res_info.get('retMsg') or str(res_info)
                return {'status': 'error', 'adId': ad_id, 'email': email, 'message': info_err_msg}
        except Exception as e:
            return {'status': 'error', 'adId': ad_id, 'email': email, 'message': str(e)}

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        results = list(executor.map(process_single_update, data))
        
    return jsonify({'status': 'success', 'results': results})

@main_bp.route('/api/bulk_create_ads', methods=['POST'])
def bulk_create_ads_ajax():
    data = request.json.get('targets', [])
    if not data:
        return jsonify({'status': 'success', 'results': []})
        
    group_name = "bb10"
    
    try:
        from payment_methods import PAYMENT_METHODS
    except:
        PAYMENT_METHODS = {}
        
    reversed_payments = {str(v).strip(): str(k) for k, v in PAYMENT_METHODS.items()}
    
    buy_emails = []
    accounts = []
    db_settings_cache = {}
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT email FROM account_roles WHERE role='buy'")
            buy_emails = [r[0] for r in cursor.fetchall()]
            
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])

            cursor.execute("CREATE TABLE IF NOT EXISTS ad_settings (config_key TEXT PRIMARY KEY, data TEXT)")
            cursor.execute("SELECT config_key, data FROM ad_settings")
            for row in cursor.fetchall():
                db_settings_cache[row[0]] = json.loads(row[1])
    except Exception as e: pass

    valid_accs = [acc for acc in accounts if acc['email'] in buy_emails]

    def process_single_create(item):
        fiat = item.get('fiat', '').upper()
        price_str = str(item.get('price', '0')).strip()
        payments = item.get('payments', [])
        pending_usdt = float(item.get('pending_usdt', 0))
        
        target_payment_types = [reversed_payments.get(p.strip(), p) for p in payments][:5]
        if not target_payment_types:
            msg = f"Không tìm thấy loại Phương thức thanh toán (auto create {fiat})"
            ui_log(f"❌ {msg}")
            return {'status': 'error', 'fiat': fiat, 'message': msg}
            
        if not valid_accs:
            msg = f"Không có tài khoản MUA (auto create {fiat})"
            ui_log(f"❌ {msg}")
            return {'status': 'error', 'fiat': fiat, 'message': msg}

        config_key = f"{fiat}_{'-'.join(sorted(payments))}"
        user_settings = {
            "qty_usdt": "2000", "min_usdt": "50", "max_usdt": "2000", "remark": "",
            "tradingPreferenceSet": {
                "hasUnPostAd": "0", "hasRegisterTime": "0", "registerTimeThreshold": "15",
                "orderFinishNumberDay30": "5", "completeRateDay30": "50",
                "hasOrderFinishNumberDay30": "0", "hasCompleteRateDay30": "0"
            }
        }
        if config_key in db_settings_cache:
            user_settings.update(db_settings_cache[config_key])
            
        user_settings['paymentPeriod'] = "30"
        if 'tradingPreferenceSet' not in user_settings:
            user_settings['tradingPreferenceSet'] = {}
        user_settings['tradingPreferenceSet']['isKyc'] = "1"
        user_settings['tradingPreferenceSet']['isEmail'] = "1"
        user_settings['tradingPreferenceSet']['isMobile'] = "1"
        user_settings['tradingPreferenceSet'].pop('nationalLimit', None)

        max_usdt_configured = float(user_settings.get('qty_usdt', 2000))
        final_qty = max_usdt_configured - pending_usdt
        if final_qty <= 0:
            return {'status': 'error', 'fiat': fiat, 'message': 'Đơn Pending đã vượt Max USDT'}
            
        qty_str = str(final_qty)
        try: min_usdt = float(user_settings.get('min_usdt', 50))
        except: min_usdt = 50.0
        try: max_usdt = float(user_settings.get('max_usdt', 2000))
        except: max_usdt = 2000.0

        shuffled_accs = list(valid_accs)
        random.shuffle(shuffled_accs)

        for acc in shuffled_accs:
            url_pm = services.BASE_URL + "/v5/p2p/user/payment/list"
            ts = str(int(time.time() * 1000))
            sig_pm = hmac.new(bytes(acc['api_secret'], "utf-8"), (ts + acc['api_key'] + "5000{}").encode("utf-8"), hashlib.sha256).hexdigest()
            headers_pm = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_pm, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
            
            try:
                res_pm = requests.post(url_pm, headers=headers_pm, data="{}", proxies=services.PROXIES, timeout=10).json()
                user_payments = res_pm.get("result", []) if str(res_pm.get("retCode", res_pm.get("ret_code"))) == "0" else []
            except:
                continue

            actual_payment_ids = []
            found_types = set()
            for up in user_payments:
                ptype = str(up.get('paymentType'))
                if ptype in target_payment_types and ptype not in found_types: 
                    actual_payment_ids.append(str(up.get('id')))
                    found_types.add(ptype)
                    
            missing_types = [t for t in target_payment_types if t not in found_types]
            if missing_types:
                continue 

            price_val = float(price_str)
            min_amt = price_val * min_usdt
            max_amt = price_val * max_usdt
            
            if '.' in price_str:
                decimals = len(price_str.split('.')[1])
                min_amt_str = f"{min_amt:.{decimals}f}"
                max_amt_str = f"{max_amt:.{decimals}f}"
            else:
                min_amt_str = str(int(round(min_amt)))
                max_amt_str = str(int(round(max_amt)))

            payload = {
                "tokenId": "USDT", "currencyId": fiat, "side": "0", "priceType": "0", "premium": "0", 
                "price": price_str, "minAmount": min_amt_str, "maxAmount": max_amt_str, 
                "remark": str(user_settings.get('remark', '')), "quantity": qty_str, "paymentPeriod": "30", 
                "itemType": "ORIGIN", "paymentIds": actual_payment_ids, "tradingPreferenceSet": user_settings.get('tradingPreferenceSet', {})
            }
            
            url_create = services.BASE_URL + "/v5/p2p/item/create"
            ts2 = str(int(time.time() * 1000))
            payload_str = json.dumps(payload)
            sig_create = hmac.new(bytes(acc['api_secret'], "utf-8"), (ts2 + acc['api_key'] + "5000" + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()
            headers_create = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_create, 'X-BAPI-TIMESTAMP': ts2, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
            
            try:
                res_create = requests.post(url_create, headers=headers_create, data=payload_str, proxies=services.PROXIES, timeout=15).json()
                if str(res_create.get("retCode", res_create.get("ret_code"))) == "0":
                    ui_log(f"✅ Auto TẠO QC Mua thành công ({fiat} - Giá: {price_str}) trên acc {acc['email']}")
                    return {'status': 'success', 'fiat': fiat, 'email': acc['email']}
                else:
                    err_msg = res_create.get('ret_msg') or res_create.get('retMsg') or str(res_create)
                    ui_log(f"❌ Lỗi Auto TẠO QC Mua ({fiat}) trên acc {acc['email']}: {err_msg}")
                    return {'status': 'error', 'fiat': fiat, 'message': err_msg}
            except Exception as e:
                return {'status': 'error', 'fiat': fiat, 'message': str(e)}

        err_msg = "Tất cả tài khoản thiếu PTTT."
        ui_log(f"❌ Auto TẠO QC Mua ({fiat}) thất bại: {err_msg}")
        return {'status': 'error', 'fiat': fiat, 'message': err_msg}

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        results = list(executor.map(process_single_create, data))
        
    return jsonify({'status': 'success', 'results': results})

@main_bp.route('/assign_p2p_order_ajax', methods=['POST'])
def assign_p2p_order_ajax():
    data = request.json
    order_id = data.get('order_id')
    fiat = data.get('fiat')
    fiat_amt = data.get('fiat_amt')
    token_amt = data.get('token_amt')
    assigned_group = data.get('group_name') 
    
    account_code = data.get('account_email', '') or data.get('account_code', '')
    account_group = data.get('account_group', '') 

    if not order_id or not assigned_group:
        return jsonify({'status': 'error', 'message': 'Thiếu mã đơn hoặc chưa chọn nhóm!'})

    if not account_code:
        origin_group = "bb10" 
        target_accs = []
        try:
            with get_auto_ads_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (origin_group,))
                row = cursor.fetchone()
                if row:
                    target_accs = json.loads(row[0])
        except: pass
        
        def check_acc(acc):
            url_info = services.BASE_URL + "/v5/p2p/order/info"
            ts = str(int(time.time() * 1000))
            payload_info = json.dumps({"orderId": str(order_id)})
            sig_info = hmac.new(bytes(acc['api_secret'], "utf-8"), (ts + acc['api_key'] + "5000" + payload_info).encode("utf-8"), hashlib.sha256).hexdigest()
            headers_info = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_info, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
            try:
                res = requests.post(url_info, headers=headers_info, data=payload_info, proxies=services.PROXIES, timeout=5).json()
                if str(res.get("retCode", res.get("ret_code", ""))) == "0":
                    return acc
            except: pass
            return None

        if target_accs:
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
                for res in executor.map(check_acc, target_accs):
                    if res:
                        account_code = res['email'] 
                        account_group = origin_group 
                        break

    try:
        with get_auto_ads_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS assigned_orders (order_id TEXT PRIMARY KEY, fiat TEXT, fiat_amt TEXT, token_amt TEXT, group_name TEXT, account_email TEXT, account_group TEXT, created_at REAL)")
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN account_email TEXT")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN account_group TEXT")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN order_status TEXT")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN is_confirmed INTEGER DEFAULT 0")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN sell_ad_id TEXT")
            except: pass
            
            cursor = conn.cursor()
            cursor.execute("SELECT created_at, is_confirmed FROM assigned_orders WHERE order_id=?", (order_id,))
            existing = cursor.fetchone()
            order_created_at = float(existing[0]) if existing else time.time()
            is_conf = int(existing[1]) if existing and len(existing) > 1 and existing[1] is not None else 0
            
            conn.execute("""
                INSERT OR REPLACE INTO assigned_orders 
                (order_id, fiat, fiat_amt, token_amt, group_name, account_email, account_group, created_at, order_status, is_confirmed) 
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (order_id, fiat, fiat_amt, token_amt, assigned_group, account_code, account_group, order_created_at, 'Pending', is_conf))
            conn.commit()
            
        return jsonify({'status': 'success', 'message': f'Đã gán đơn {order_id} cho nhóm {assigned_group.upper()} thành công!'})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})


@main_bp.route('/api/confirm_order', methods=['POST'])
def api_confirm_order():
    data = request.json
    order_id = data.get('order_id')
    
    if not order_id:
        return jsonify({'status': 'error', 'message': 'Thiếu order_id'})

    try:
        with get_auto_ads_conn() as conn:
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN is_confirmed INTEGER DEFAULT 0")
            except: pass
            
            conn.execute("UPDATE assigned_orders SET is_confirmed = 1 WHERE order_id = ?", (order_id,))
            conn.commit()

        return jsonify({'status': 'success', 'message': f'Đã xác nhận đơn {order_id} thành công!'})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)})


@main_bp.route('/api/assigned_orders', methods=['GET'])
def api_assigned_orders():
    debug_log("--- GỌI API /api/assigned_orders ---")
    try:
        orders = []
        raw_db_orders = []
        
        pending_warnings = {}
        try:
            with db.engine.connect() as db_conn:
                rows = db_conn.execute(text("SELECT data FROM pending_cache")).fetchall()
                for r in rows:
                    if r[0]:
                        items = json.loads(r[0])
                        for item in items:
                            if item.get('stats_warning'):
                                pending_warnings[str(item.get('id'))] = True
        except: pass

        with get_auto_ads_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS assigned_orders (order_id TEXT PRIMARY KEY, fiat TEXT, fiat_amt TEXT, token_amt TEXT, group_name TEXT, account_email TEXT, account_group TEXT, created_at REAL)")
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN account_email TEXT")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN account_group TEXT")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN order_status TEXT")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN is_confirmed INTEGER DEFAULT 0")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN sell_ad_id TEXT")
            except: pass
            
            cursor = conn.cursor()
            cursor.execute("SELECT order_id, fiat, fiat_amt, token_amt, group_name, account_email, account_group, created_at, order_status, is_confirmed FROM assigned_orders ORDER BY created_at DESC LIMIT 500")
            
            for row in cursor.fetchall():
                o_id = str(row[0])
                order_status_db = row[8] if (len(row) > 8 and row[8]) else "Pending"
                is_confirmed_db = row[9] if (len(row) > 9 and row[9] is not None) else 0
                
                is_volume_warning = pending_warnings.get(o_id, False)

                order = {
                    "order_id": o_id,
                    "fiat": row[1],
                    "fiat_amount": row[2],
                    "usdt_amount": row[3],
                    "assigned_group": row[4],
                    "account_code": row[5] or "",
                    "account_group": row[6] or "",
                    "timestamp": row[7],
                    "order_status": order_status_db,
                    "order_status_text": ORDER_STATUS_MAP.get(str(order_status_db), str(order_status_db)),
                    "is_volume_warning": is_volume_warning,
                    "is_confirmed": int(is_confirmed_db)
                }
                raw_db_orders.append(order)

        all_accounts = []
        try:
            with get_auto_ads_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT group_name, accounts_json FROM auto_ads_accounts")
                for row in cursor.fetchall():
                    g_name = row[0]
                    accs = json.loads(row[1]) if row[1] else []
                    for a in accs:
                        a['group_name'] = g_name
                        all_accounts.append(a)
        except: pass

        if not all_accounts:
            try:
                with db.engine.connect() as db_conn:
                    rows = db_conn.execute(text("SELECT group_name, accounts_data FROM accounts_cache")).fetchall()
                    for r in rows:
                        g_name = r[0]
                        accs = json.loads(r[1]) if r[1] else []
                        for a in accs:
                            a['group_name'] = g_name
                            all_accounts.append(a)
            except: pass

        orders_to_delete = []

        if all_accounts and raw_db_orders:
            def check_live_status(mo):
                order_id = str(mo['order_id'])
                account_code = mo['account_code']
                order_age_seconds = time.time() - float(mo['timestamp'])
                is_older_than_7_days = order_age_seconds > (7 * 24 * 3600)

                if not account_code:
                    for acc in all_accounts:
                        url_info = services.BASE_URL + "/v5/p2p/order/info"
                        ts = str(int(time.time() * 1000))
                        payload_info = json.dumps({"orderId": order_id})
                        sig_info = hmac.new(bytes(acc['api_secret'], "utf-8"), (ts + acc['api_key'] + "5000" + payload_info).encode("utf-8"), hashlib.sha256).hexdigest()
                        headers_info = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_info, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
                        try:
                            res = requests.post(url_info, headers=headers_info, data=payload_info, proxies=services.PROXIES, timeout=5).json()
                            ret_code = str(res.get("retCode", res.get("ret_code", "")))
                            if ret_code == "0":
                                status = str(res.get("result", {}).get("status", ""))
                                is_completed_or_cancelled = (status.isdigit() and int(status) >= 40 and int(status) not in [90, 100, 110])
                                
                                if is_completed_or_cancelled and is_older_than_7_days: 
                                    return 'delete', order_id, None, None, None
                                    
                                return 'update', order_id, acc['email'], acc['group_name'], status
                        except: pass
                    return 'ignore', order_id, None, None, None

                target_acc = next((a for a in all_accounts if a['email'] == account_code), None)
                if target_acc:
                    url_info = services.BASE_URL + "/v5/p2p/order/info"
                    ts = str(int(time.time() * 1000))
                    payload_info = json.dumps({"orderId": order_id})
                    sig_info = hmac.new(bytes(target_acc['api_secret'], "utf-8"), (ts + target_acc['api_key'] + "5000" + payload_info).encode("utf-8"), hashlib.sha256).hexdigest()
                    headers_info = { 'X-BAPI-API-KEY': target_acc['api_key'], 'X-BAPI-SIGN': sig_info, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
                    try:
                        res = requests.post(url_info, headers=headers_info, data=payload_info, proxies=services.PROXIES, timeout=5).json()
                        ret_code = str(res.get("retCode", res.get("ret_code", "")))
                        
                        if ret_code == "0":
                            status = str(res.get("result", {}).get("status", ""))
                            is_completed_or_cancelled = (status.isdigit() and int(status) >= 40 and int(status) not in [90, 100, 110])
                            
                            if is_completed_or_cancelled and is_older_than_7_days: 
                                return 'delete', order_id, None, None, None
                                
                            if status != str(mo['order_status']):
                                return 'update', order_id, account_code, mo['account_group'], status
                                
                            return 'keep', order_id, account_code, mo['account_group'], mo['order_status']
                        
                        elif ret_code == "41200": 
                            if is_older_than_7_days:
                                return 'delete', order_id, None, None, None
                    except: pass

                return 'keep', order_id, account_code, mo['account_group'], mo['order_status']

            updates = []
            
            with concurrent.futures.ThreadPoolExecutor(max_workers=15) as executor:
                for action, o_id, a_code, a_group, o_status in executor.map(check_live_status, raw_db_orders):
                    if action == 'delete':
                        orders_to_delete.append((o_id,))
                    elif action == 'update':
                        updates.append((a_code, a_group, o_status, o_id))
                        for mo in raw_db_orders:
                            if mo['order_id'] == o_id:
                                mo['account_code'] = a_code
                                mo['account_group'] = a_group
                                mo['order_status'] = o_status
                                mo['order_status_text'] = ORDER_STATUS_MAP.get(str(o_status), str(o_status))
                                orders.append(mo)
                    elif action == 'keep':
                        for mo in raw_db_orders:
                            if mo['order_id'] == o_id:
                                orders.append(mo)

            try:
                with get_auto_ads_conn() as conn:
                    if orders_to_delete:
                        conn.executemany("DELETE FROM assigned_orders WHERE order_id=?", orders_to_delete)
                    if updates:
                        conn.executemany("UPDATE assigned_orders SET account_email=?, account_group=?, order_status=? WHERE order_id=?", updates)
                    conn.commit()
            except Exception as e: 
                debug_log(f"Lỗi update/delete DB: {e}")

        else:
            orders = raw_db_orders

        return jsonify({'status': 'success', 'data': orders})
    except Exception as e:
        debug_log(f"Lỗi tổng Exception API: {e}")
        return jsonify({'status': 'error', 'message': str(e)})

# ==========================================
# LOGIC MỚI: TẠO QC BÁN CHO ĐƠN "ĐÃ XÁC NHẬN"
# ==========================================
@main_bp.route('/api/create_sell_ads_for_confirmed', methods=['POST'])
def create_sell_ads_for_confirmed():
    data = request.json
    config_key = data.get('config_key')
    fiat = data.get('fiat', '').upper()
    sell_price_str = str(data.get('price', '0')).strip()
    orders = data.get('orders', [])  
    group_name = "bb10"

    if not orders:
        return jsonify({'status': 'error', 'message': 'Không có đơn BUY nào hợp lệ được truyền lên!'})

    orders_to_process = orders
    try:
        with get_auto_ads_conn() as conn:
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN sell_ad_id TEXT")
            except: pass
    except: pass

    sell_emails = []
    accounts = []
    db_settings = {}
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT email FROM account_roles WHERE role='sell'")
            sell_emails = [r[0] for r in cursor.fetchall()]
            
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
                
            cursor.execute("SELECT data FROM ad_settings WHERE config_key=?", (config_key,))
            row_cfg = cursor.fetchone()
            if row_cfg:
                db_settings = json.loads(row_cfg[0])
    except Exception as e: pass

    valid_sell_accs = [acc for acc in accounts if acc['email'] in sell_emails]
    if not valid_sell_accs:
        msg = 'Nhóm BB10 KHÔNG CÓ TÀI KHOẢN NÀO GẮN NHÃN BÁN!'
        ui_log(f"❌ Tạo QC Bán thất bại: {msg}")
        return jsonify({'status': 'error', 'message': msg})

    # ==========================================
    # QUÉT ĐIỀU KIỆN 1: TÌM QC BÁN ONLINE 
    # ==========================================
    active_sell_amounts = {}
    def fetch_active_ads_for_dup_check(acc):
        try:
            return services.fetch_personal_ads(acc['api_key'], acc['api_secret'], acc['email']) or []
        except: return []

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(fetch_active_ads_for_dup_check, acc) for acc in valid_sell_accs]
        for future in concurrent.futures.as_completed(futures):
            for ad in future.result():
                if str(ad.get('side')) == '1' and str(ad.get('status')) == '10' and str(ad.get('currencyId', '')).upper() == fiat:
                    try:
                        min_amt = float(str(ad.get('minAmount')).replace(',', '').strip())
                        max_amt = float(str(ad.get('maxAmount')).replace(',', '').strip())
                        if min_amt == max_amt:
                            active_sell_amounts[min_amt] = str(ad.get('id'))
                    except: pass

    # ==========================================
    # QUÉT ĐIỀU KIỆN 2: TÌM ĐƠN BÁN PENDING
    # ==========================================
    active_sell_orders_amounts = set()
    try:
        with db.engine.connect() as db_conn:
            rows = db_conn.execute(text("SELECT data FROM pending_cache")).fetchall()
            for r in rows:
                if r[0]:
                    items = json.loads(r[0])
                    for item in items:
                        if str(item.get('side')) == '1' and str(item.get('currencyId', '')).upper() == fiat:
                            amt = float(item.get('amount', 0))
                            active_sell_orders_amounts.add(amt)
    except Exception as e:
        pass

    user_settings = db_settings.get(config_key, {})
    pref_set = user_settings.get('tradingPreferenceSet', {})
    remark = user_settings.get('remark', '')

    def get_user_payment_ids(api_key, api_secret):
        url = services.BASE_URL + "/v5/p2p/user/payment/list"
        timestamp = str(int(time.time() * 1000))
        recv_window = "5000"
        payload_str = "{}"
        param_str = timestamp + api_key + recv_window + payload_str
        signature = hmac.new(bytes(api_secret, "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
        headers = { 'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': signature, 'X-BAPI-TIMESTAMP': timestamp, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json' }
        try:
            res = requests.post(url, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=10).json()
            if str(res.get("retCode", res.get("ret_code"))) == "0": return res.get("result", [])
        except: pass
        return []

    results = []
    for order_info in orders_to_process:
        fiat_amt = order_info['fiat_amt']
        fiat_amt_val = float(fiat_amt)
        order_id = order_info['order_id']
        
        order_ptype = str(order_info.get('payment_type', '')).strip()

        if not order_ptype or order_ptype == 'None' or order_ptype == '':
            found_ptype = None
            
            target_acc = None
            try:
                with get_auto_ads_conn() as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT account_email FROM assigned_orders WHERE order_id=?", (order_id,))
                    row = cursor.fetchone()
                    if row and row[0]:
                        acc_email = row[0]
                        target_acc = next((a for a in accounts if a['email'] == acc_email), None)
            except Exception as e:
                pass
                
            accs_to_try = [target_acc] if target_acc else accounts
            
            for acc in accs_to_try:
                if not acc: continue
                try:
                    url_info = services.BASE_URL + "/v5/p2p/order/info"
                    ts = str(int(time.time() * 1000))
                    payload_info = json.dumps({"orderId": str(order_id)})
                    sig_info = hmac.new(bytes(acc['api_secret'], "utf-8"), (ts + acc['api_key'] + "5000" + payload_info).encode("utf-8"), hashlib.sha256).hexdigest()
                    headers_info = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_info, 'X-BAPI-TIMESTAMP': ts, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
                    
                    res_raw = requests.post(url_info, headers=headers_info, data=payload_info, proxies=services.PROXIES, timeout=5)
                    res_json = res_raw.json()
                    
                    ret_code = str(res_json.get("retCode", res_json.get("ret_code", "")))
                    if ret_code == "0":
                        res_data = res_json.get("result", {})
                        
                        conf_term = res_data.get('confTerm') or res_data.get('confirmedPayTerm') or {}
                        if isinstance(conf_term, dict) and 'paymentType' in conf_term:
                            found_ptype = str(conf_term.get('paymentType'))
                        
                        if found_ptype is None:
                            term_list = res_data.get('termList') or res_data.get('paymentTermList') or []
                            if isinstance(term_list, list) and len(term_list) > 0 and isinstance(term_list[0], dict):
                                if 'paymentType' in term_list[0]:
                                    found_ptype = str(term_list[0].get('paymentType'))
                                
                        if found_ptype is None and 'paymentType' in res_data:
                            found_ptype = str(res_data.get('paymentType'))
                            
                        if found_ptype is not None:
                            break 
                except: pass
            
            if found_ptype is not None:
                order_ptype = found_ptype
            else:
                msg = f"❌ Đơn {order_id} => THẤT B���I: Server Không xác định được mã PTTT (paymentType) để tạo Ad Bán."
                results.append(msg)
                ui_log(msg)
                continue

        order_target_payment_types = [order_ptype]

        has_active_ad = fiat_amt_val in active_sell_amounts
        has_pending_sell_order = fiat_amt_val in active_sell_orders_amounts

        if has_active_ad or has_pending_sell_order:
            reasons = []
            if has_active_ad:
                reasons.append(f"đã có QC Online (ID {active_sell_amounts[fiat_amt_val]})")
                try:
                    with get_auto_ads_conn() as conn:
                        conn.execute("UPDATE assigned_orders SET sell_ad_id = ? WHERE order_id = ?", (active_sell_amounts[fiat_amt_val], order_id))
                        conn.commit()
                except: pass
            if has_pending_sell_order:
                reasons.append("đã có Đơn Bán Pending khớp số tiền")
                
            results.append(f"⚠️ Bỏ qua: Đơn {order_id} {' và '.join(reasons)}.")
            continue

        specific_price = None
        try:
            with db.engine.connect() as db_conn:
                row = db_conn.execute(text("SELECT prev_expected_sell_price FROM pending_order_prices WHERE order_id=:oid"), {"oid": order_id}).fetchone()
                if row and row[0]:
                    specific_price = float(row[0])
        except Exception as e:
            pass
        
        if specific_price and specific_price > 0:
            sell_price_val = specific_price
            if '.' in sell_price_str:
                decimals = len(sell_price_str.split('.')[1])
                final_sell_price_str = f"{sell_price_val:.{decimals}f}"
            else:
                final_sell_price_str = str(int(round(sell_price_val)))
        else:
            sell_price_val = float(sell_price_str)
            final_sell_price_str = sell_price_str

        random.shuffle(valid_sell_accs)
        created_ad_id = None
        acc_used = None
        last_raw_error = f"Tất cả acc BÁN đều KHÔNG có Phương Thức Thanh Toán ID [{order_ptype}] giống như đơn Mua."

        for acc in valid_sell_accs:
            user_payments = get_user_payment_ids(acc['api_key'], acc['api_secret'])
            actual_payment_ids = []
            found_types = set()
            for up in user_payments:
                ptype = str(up.get('paymentType'))
                if ptype in order_target_payment_types and ptype not in found_types: 
                    actual_payment_ids.append(str(up.get('id')))
                    found_types.add(ptype)
                    
            missing_types = [t for t in order_target_payment_types if t not in found_types]
            if missing_types:
                continue

            min_amt_str = f"{fiat_amt_val:.2f}"
            if '.' in final_sell_price_str:
                decimals = len(final_sell_price_str.split('.')[1])
                min_amt_str = f"{fiat_amt_val:.{decimals}f}"
            else:
                min_amt_str = str(int(round(fiat_amt_val)))
                
            max_amt_str = min_amt_str
            
            qty_val = (fiat_amt_val / sell_price_val) + 1.0
            qty_str = f"{qty_val:.4f}"

            payload = {
                "tokenId": "USDT", 
                "currencyId": fiat, 
                "side": "1", 
                "priceType": "0", 
                "premium": "0", 
                "price": final_sell_price_str, 
                "minAmount": min_amt_str, 
                "maxAmount": max_amt_str, 
                "remark": remark, 
                "quantity": qty_str, 
                "paymentPeriod": "30", 
                "itemType": "ORIGIN", 
                "paymentIds": actual_payment_ids, 
                "tradingPreferenceSet": pref_set
            }
            
            url_create = services.BASE_URL + "/v5/p2p/item/create"
            ts2 = str(int(time.time() * 1000))
            payload_str = json.dumps(payload)
            sig_create = hmac.new(bytes(acc['api_secret'], "utf-8"), (ts2 + acc['api_key'] + "5000" + payload_str).encode("utf-8"), hashlib.sha256).hexdigest()
            headers_create = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_create, 'X-BAPI-TIMESTAMP': ts2, 'X-BAPI-RECV-WINDOW': "5000", 'Content-Type': 'application/json' }
            
            try:
                res_create = requests.post(url_create, headers=headers_create, data=payload_str, proxies=services.PROXIES, timeout=15).json()
                if str(res_create.get("retCode", res_create.get("ret_code"))) == "0":
                    created_ad_id = res_create.get("result", {}).get("itemId", "")
                    acc_used = acc['email']
                    break 
                else:
                    ret_msg = res_create.get('ret_msg') or res_create.get('retMsg') or str(res_create)
                    last_raw_error = f"Lỗi: ({acc['email']}) {ret_msg}"
            except Exception as e: 
                last_raw_error = f"Lỗi: ({acc['email']}) Lỗi kết nối: {str(e)}"
        
        if created_ad_id:
            try:
                with get_auto_ads_conn() as conn:
                    conn.execute("UPDATE assigned_orders SET sell_ad_id = ? WHERE order_id = ?", (created_ad_id, order_id))
                    conn.commit()
            except: pass
            
            msg = f"✅ Tạo QC Bán thành công cho đơn {order_id} (trên acc {acc_used}). ID: {created_ad_id}"
            results.append(msg)
            ui_log(msg)
        else:
            msg = f"❌ Đơn {order_id} => THẤT BẠI khi tạo QC Bán: {last_raw_error}"
            results.append(msg)
            ui_log(msg)

    has_success = any("✅" in msg for msg in results)
    if not has_success:
        return jsonify({'status': 'error', 'message': "\n".join(results)})
    else:
        return jsonify({'status': 'success', 'message': "\n".join(results)})