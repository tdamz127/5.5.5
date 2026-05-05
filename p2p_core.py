import time, hmac, hashlib, json, requests, concurrent.futures, math
from sqlalchemy import text, cast, Float
from extensions import db
from models import CurrencyMargin, Setting, P2PData
import services
from payment_methods import PAYMENT_METHODS

def fetch_order_history_from_api(order_data):
    try:
        group = order_data.get('group_name')
        email = order_data.get('account_name')
        order_id = str(order_data.get('id'))
        
        if not group or not email or not order_id: return None, None
        
        api_key, api_secret = None, None
        
        for _ in range(5):
            try:
                with db.engine.connect() as conn:
                    row = conn.execute(text("SELECT accounts_data FROM accounts_cache WHERE group_name=:g"), {"g": group}).fetchone()
                    if row:
                        accs = json.loads(row[0])
                        for a in accs:
                            if a.get('email') == email:
                                api_key, api_secret = a.get('api_key'), a.get('api_secret')
                                break
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(0.5)
                else: break
        
        if not api_key or not api_secret: return None, None
        
        url = services.BASE_URL + "/v5/p2p/order/info"
        payload_str = json.dumps({"orderId": order_id})
        ts = str(int(time.time() * 1000))
        recv = "5000"
        
        param = ts + api_key + recv + payload_str
        sig = hmac.new(bytes(api_secret, "utf-8"), param.encode("utf-8"), hashlib.sha256).hexdigest()
        headers = {
            'X-BAPI-API-KEY': api_key, 
            'X-BAPI-SIGN': sig, 
            'X-BAPI-TIMESTAMP': ts, 
            'X-BAPI-RECV-WINDOW': recv,
            'Content-Type': 'application/json'
        }
        
        response = requests.post(url, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=5)
        res = response.json()
        
        if str(res.get('retCode', res.get('ret_code'))) == "0":
            result = res.get('result', {})
            return str(result.get('status')), result
            
    except Exception as e:
        pass 
        
    return None, None

def process_and_track_pairs():
    try:
        all_pending = []
        for _ in range(5):
            try:
                with db.engine.connect() as conn:
                    rows = conn.execute(text("SELECT data FROM pending_cache")).fetchall()
                    for r in rows:
                        if r[0]: all_pending.extend(json.loads(r[0]))
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(0.5)
                else: break
                
        pending_dict = {str(o['id']): o for o in all_pending}
        curr_time = time.time()
        
        pending_history = {}
        for _ in range(5):
            try:
                with db.engine.connect() as conn:
                    rows = conn.execute(text("SELECT order_id, raw_data FROM order_history WHERE status='0'")).fetchall()
                    for r in rows:
                        pending_history[str(r[0])] = json.loads(r[1])
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(0.5)
                else: break
                
        history_updates = []
        for oid, old_data in pending_history.items():
            if oid not in pending_dict:
                new_status, history_data = fetch_order_history_from_api(old_data)
                if new_status:
                    if history_data:
                        for key in ['status', 'finishTime', 'cancelTime']:
                            if key in history_data: old_data[key] = history_data[key]
                    old_data['status'] = new_status
                    history_updates.append({"oid": oid, "raw": json.dumps(old_data), "st": new_status})
                    
        for item in all_pending:
            oid = str(item['id'])
            if oid not in pending_history:
                history_updates.append({"oid": oid, "raw": json.dumps(item), "st": "0"})
                
        if history_updates:
            for _ in range(5):
                try:
                    with db.engine.connect() as conn:
                        for hu in history_updates:
                            conn.execute(text("INSERT OR REPLACE INTO order_history (order_id, raw_data, status, updated_at) VALUES (:oid, :raw, :st, :ts)"),
                                         {"oid": hu["oid"], "raw": hu["raw"], "st": hu["st"], "ts": curr_time})
                        conn.execute(text("DELETE FROM order_history WHERE updated_at < :old"), {"old": curr_time - 86400 * 30})
                        conn.commit()
                    break
                except Exception as e:
                    if 'locked' in str(e).lower(): time.sleep(0.5)
                    else: break
        
        tracked_pairs = {}
        for _ in range(5):
            try:
                with db.engine.connect() as conn:
                    rows = conn.execute(text("SELECT pair_id, buy_order_id, sell_order_id, buy_data, sell_data, buy_pending, sell_pending FROM tracked_pairs")).fetchall()
                    for r in rows:
                        tracked_pairs[r[0]] = {
                            "buy_id": r[1], "sell_id": r[2],
                            "buy_data": json.loads(r[3]), "sell_data": json.loads(r[4]),
                            "buy_pending": r[5], "sell_pending": r[6]
                        }
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(0.5)
                else: break

        FINISHED_STATUSES = ['50'] 
        CANCELLED_STATUSES = ['40', '70', '80']
        CLOSED_STATUSES = FINISHED_STATUSES + CANCELLED_STATUSES
        
        for pid, pdata in tracked_pairs.items():
            buy_id = pdata["buy_id"]
            sell_id = pdata["sell_id"]
            b_data = pdata["buy_data"]
            s_data = pdata["sell_data"]
            
            b_curr_status = str(b_data.get('status', '')) if b_data else ''
            s_curr_status = str(s_data.get('status', '')) if s_data else ''
            
            if pdata["buy_pending"] == 1 or (pdata["buy_pending"] == 0 and b_curr_status not in CLOSED_STATUSES):
                if buy_id in pending_dict:
                    b_data = pending_dict[buy_id]
                    pdata["buy_pending"] = 1 
                else:
                    new_status, history_data = fetch_order_history_from_api(b_data)
                    if new_status:
                        b_data['status'] = new_status
                        if history_data:
                            for key in ['status', 'finishTime', 'cancelTime']:
                                if key in history_data:
                                    b_data[key] = history_data[key]
                                    
                        if str(new_status) in CLOSED_STATUSES: 
                            pdata["buy_pending"] = 0
                    else: 
                        pdata["buy_pending"] = 0 
                    
            if pdata["sell_pending"] == 1 or (pdata["sell_pending"] == 0 and s_curr_status not in CLOSED_STATUSES):
                if sell_id in pending_dict:
                    s_data = pending_dict[sell_id]
                    pdata["sell_pending"] = 1
                else:
                    new_status, history_data = fetch_order_history_from_api(s_data)
                    if new_status:
                        s_data['status'] = new_status
                        if history_data:
                            for key in ['status', 'finishTime', 'cancelTime']:
                                if key in history_data:
                                    s_data[key] = history_data[key]
                                    
                        if str(new_status) in CLOSED_STATUSES: 
                            pdata["sell_pending"] = 0
                    else: 
                        pdata["sell_pending"] = 0
            
            pdata["buy_data"] = b_data
            pdata["sell_data"] = s_data

        orphan_buys = []
        orphan_sells = []
        locked_buy_ids = set()
        locked_sell_ids = set()

        for pid, pdata in tracked_pairs.items():
            b_data = pdata["buy_data"]
            s_data = pdata["sell_data"]
            b_status = str(b_data.get('status', '')) if b_data else ''
            s_status = str(s_data.get('status', '')) if s_data else ''

            b_cancelled = b_status in CANCELLED_STATUSES
            s_cancelled = s_status in CANCELLED_STATUSES

            if b_data and not b_cancelled and s_cancelled:
                orphan_buys.append({"data": b_data, "old_pid": pid})
                if s_data: locked_sell_ids.add(str(s_data.get('id'))) 
            elif s_data and not s_cancelled and b_cancelled:
                orphan_sells.append({"data": s_data, "old_pid": pid})
                if b_data: locked_buy_ids.add(str(b_data.get('id')))
            else:
                if b_data: locked_buy_ids.add(str(b_data.get('id')))
                if s_data: locked_sell_ids.add(str(s_data.get('id')))

        orphan_b_ids = {str(ob["data"]["id"]) for ob in orphan_buys}
        orphan_s_ids = {str(os["data"]["id"]) for os in orphan_sells}

        available_buys = [{"data": o, "old_pid": None} for o in all_pending if str(o['side']) == '0' and str(o['id']) not in locked_buy_ids and str(o['id']) not in orphan_b_ids]
        available_sells = [{"data": o, "old_pid": None} for o in all_pending if str(o['side']) == '1' and str(o['id']) not in locked_sell_ids and str(o['id']) not in orphan_s_ids]

        pool_buys = orphan_buys + available_buys
        pool_sells = orphan_sells + available_sells
        
        fiat_tolerances = getattr(services, 'FIAT_TOLERANCES', {})
        
        new_pairs_to_create = []
        pids_to_delete = set()
        
        for b_item in pool_buys:
            b_data = b_item["data"]
            matched_s_item = None
            buy_amt = float(b_data.get('amount', 0))
            buy_cur = b_data.get('currencyId')
            tol = fiat_tolerances.get(buy_cur, 0)
            
            for s_item in pool_sells:
                s_data = s_item["data"]
                if s_data.get('currencyId') == buy_cur and abs(buy_amt - float(s_data.get('amount', 0))) <= tol:
                    matched_s_item = s_item
                    break
                    
            if matched_s_item:
                pool_sells.remove(matched_s_item)
                new_pairs_to_create.append({"buy": b_data, "sell": matched_s_item["data"]})
                if b_item["old_pid"]: pids_to_delete.add(b_item["old_pid"])
                if matched_s_item["old_pid"]: pids_to_delete.add(matched_s_item["old_pid"])
        
        for _ in range(5):
            try:
                with db.engine.connect() as conn:
                    for old_pid in pids_to_delete:
                        conn.execute(text("DELETE FROM tracked_pairs WHERE pair_id=:pid"), {"pid": old_pid})
                        if old_pid in tracked_pairs:
                            del tracked_pairs[old_pid]
                    
                    for p in new_pairs_to_create:
                        b_data = p['buy']
                        s_data = p['sell']
                        buy_id = str(b_data['id'])
                        sell_id = str(s_data['id'])
                        pair_id = f"{buy_id}_{sell_id}"
                        currency = b_data.get('currencyId')
                        
                        b_status = str(b_data.get('status', ''))
                        s_status = str(s_data.get('status', ''))
                        b_pending = 0 if b_status in CLOSED_STATUSES else 1
                        s_pending = 0 if s_status in CLOSED_STATUSES else 1

                        conn.execute(text("""
                            INSERT INTO tracked_pairs (pair_id, buy_order_id, sell_order_id, currency, buy_data, sell_data, buy_pending, sell_pending, updated_at)
                            VALUES (:pid, :b_id, :s_id, :cur, :b_data, :s_data, :b_p, :s_p, :ts)
                        """), {
                            "pid": pair_id, "b_id": buy_id, "s_id": sell_id, "cur": currency,
                            "b_data": json.dumps(b_data), "s_data": json.dumps(s_data), 
                            "b_p": b_pending, "s_p": s_pending, "ts": curr_time
                        })
                        
                    for pid, pdata in tracked_pairs.items():
                        conn.execute(text("""
                            UPDATE tracked_pairs 
                            SET buy_data=:b_data, sell_data=:s_data, buy_pending=:b_p, sell_pending=:s_p, updated_at=:ts
                            WHERE pair_id=:pid
                        """), {
                            "b_data": json.dumps(pdata["buy_data"]), "s_data": json.dumps(pdata["sell_data"]),
                            "b_p": pdata["buy_pending"], "s_p": pdata["sell_pending"], "ts": curr_time, "pid": pid
                        })
                        
                    conn.execute(text("DELETE FROM tracked_pairs WHERE buy_pending=0 AND sell_pending=0 AND updated_at < :old"), {"old": curr_time - 86400 * 30})
                    conn.commit()
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(0.5)
                else: break
            
    except Exception as e:
        print(f"Error in process_and_track_pairs: {e}")

def fetch_and_calculate_for_group(group_name):
    accounts = []
    try:
        with db.engine.connect() as conn:
            row = conn.execute(text("SELECT accounts_data FROM accounts_cache WHERE group_name=:g"), {"g": group_name}).fetchone()
        if row: accounts = json.loads(row[0])
    except: pass
    
    if not accounts: accounts = services.get_accounts_by_sheet(group_name)
    if not accounts: return []
    
    internal_uids_set = set()
    try:
        with db.engine.connect() as conn:
            row = conn.execute(text("SELECT uids_data FROM internal_uids_cache WHERE id=1")).fetchone()
            if row and row[0]: internal_uids_set = set(json.loads(row[0]))
    except: pass

    margin_configs = {}
    try:
        margins_db = CurrencyMargin.query.all()
        for m in margins_db:
            margin_configs[m.currency] = {
                'margin': m.margin,
                'alert_threshold': m.alert_threshold,
                'max_top_sell': m.max_top_sell if m.max_top_sell is not None else 5,
                'margin_share_pct': m.margin_share_pct if m.margin_share_pct is not None else 50.0
            }
    except: pass
    finally: db.session.commit() 
    
    scam_min_usdt, scam_history_usdt, scam_spike_percent, scam_spike_percent_tier2, scam_exempt_volume, scam_exempt_avg, scam_exempt_z = 200.0, 150.0, 300.0, 1000.0, 50000.0, 500.0, 500000.0
    try:
        setting_db = Setting.query.first()
        if setting_db:
            if setting_db.scam_min_usdt is not None: scam_min_usdt = setting_db.scam_min_usdt
            if setting_db.scam_history_usdt is not None: scam_history_usdt = setting_db.scam_history_usdt
            if setting_db.scam_spike_percent is not None: scam_spike_percent = setting_db.scam_spike_percent
            if getattr(setting_db, 'scam_spike_percent_tier2', None) is not None: scam_spike_percent_tier2 = setting_db.scam_spike_percent_tier2
            
        with db.engine.connect() as conn:
            v = conn.execute(text("SELECT scam_exempt_volume FROM setting WHERE id=1")).scalar()
            if v is not None: scam_exempt_volume = float(v)
            a = conn.execute(text("SELECT scam_exempt_avg FROM setting WHERE id=1")).scalar()
            if a is not None: scam_exempt_avg = float(a)
            z = conn.execute(text("SELECT scam_exempt_z FROM setting WHERE id=1")).scalar()
            if z is not None: scam_exempt_z = float(z)
    except: pass
    finally: db.session.commit()

    kyc_cache_dict = {}
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT order_id, kyc_country_code, extra_stats FROM order_kyc_cache")).fetchall()
            for r in rows: 
                try: stats = json.loads(r[2]) if r[2] else None
                except: stats = None
                kyc_cache_dict[str(r[0])] = {'kyc': r[1], 'stats': stats}
    except: pass
    
    all_orders = []

    def fetch_for_account(acc):
        api_key, api_secret, acc_name = acc['api_key'], acc['api_secret'], acc['email']
        url = services.BASE_URL + "/v5/p2p/order/pending/simplifyList"
        timestamp = str(int(time.time() * 1000))
        recv_window = "5000"
        payload_str = json.dumps({"page": "1", "size": "30"})
        param_str = timestamp + api_key + recv_window + payload_str
        signature = hmac.new(bytes(api_secret, "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
        headers = {'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': signature, 'X-BAPI-TIMESTAMP': timestamp, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json'}
        try:
            res = requests.post(url, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=10).json()
            if str(res.get('retCode', res.get('ret_code'))) == "0":
                raw_items = res.get('result', {}).get('items', [])
                items = [it for it in raw_items if str(it.get('targetUserId', '')).strip() not in internal_uids_set]
                
                def process_item(item):
                    item['account_name'], item['group_name'] = acc_name, group_name
                    currency_id = item.get('currencyId')
                    item['target_margin'] = margin_configs.get(currency_id, {}).get('margin', 0.0)
                    order_id = str(item.get('id', ''))
                    
                    try:
                        info_url = services.BASE_URL + "/v5/p2p/order/info"
                        info_payload_str = json.dumps({"orderId": order_id})
                        info_ts = str(int(time.time() * 1000))
                        info_param = info_ts + api_key + recv_window + info_payload_str
                        info_sig = hmac.new(bytes(api_secret, "utf-8"), info_param.encode("utf-8"), hashlib.sha256).hexdigest()
                        info_headers = {'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': info_sig, 'X-BAPI-TIMESTAMP': info_ts, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json'}
                        info_res = requests.post(info_url, headers=info_headers, data=info_payload_str, proxies=services.PROXIES, timeout=5).json()
                        if str(info_res.get('retCode', info_res.get('ret_code'))) == "0":
                            order_info = info_res.get('result', {})
                            confirmed_pay_term = order_info.get('confirmedPayTerm', {})
                            if confirmed_pay_term and 'paymentType' in confirmed_pay_term and str(confirmed_pay_term['paymentType']) != "0":
                                item['payment_method_name'] = PAYMENT_METHODS.get(str(confirmed_pay_term['paymentType']), str(confirmed_pay_term['paymentType']))
                            else:
                                p_terms = order_info.get('paymentTerm', item.get('paymentTerm', []))
                                if p_terms and isinstance(p_terms, list): item['payment_method_name'] = ", ".join([PAYMENT_METHODS.get(str(p), str(p)) for p in p_terms])
                                else: item['payment_method_name'] = "Chưa chọn"
                        else: item['payment_method_name'] = "Không rõ"
                    except: item['payment_method_name'] = "Lỗi PTTT"

                    raw_qty = item.get('notifyTokenQuantity')
                    if not raw_qty:
                        try: raw_qty = float(item.get('amount', 0)) / float(item.get('price', 1))
                        except: raw_qty = 0
                    current_usdt = float(raw_qty)
                    item['current_usdt'] = current_usdt

                    cached = kyc_cache_dict.get(order_id)
                    if cached and cached.get('stats'):
                        item['kycCountryCode'] = cached['kyc']
                        item['stats_avg_30d'] = cached['stats'].get('avg_30d', 0)
                        item['stats_avg_total'] = cached['stats'].get('avg_total', 0)
                        item['stats_total_trade'] = cached['stats'].get('total_trade', 0)
                        warning = 0
                        if str(item.get('side')) == '1' and current_usdt >= scam_min_usdt:
                            if item['stats_total_trade'] > scam_exempt_z: warning = 0
                            elif item['stats_total_trade'] > scam_exempt_volume and item['stats_avg_total'] > scam_exempt_avg: warning = 0
                            elif item['stats_avg_30d'] < scam_history_usdt or item['stats_avg_total'] < scam_history_usdt:
                                base_avg = (item['stats_avg_30d'] + item['stats_avg_total']) / 2
                                if current_usdt >= (base_avg * (scam_spike_percent_tier2 / 100.0)): warning = 2
                                elif current_usdt >= (base_avg * (scam_spike_percent / 100.0)): warning = 1
                        item['stats_warning'] = warning
                        item['needs_cache_update'] = False 
                    else:
                        target_uid = str(item.get('targetUserId', ''))
                        try:
                            if target_uid and order_id:
                                kyc_url = services.BASE_URL + "/v5/p2p/user/order/personal/info"
                                kyc_payload_str = json.dumps({"originalUid": target_uid, "orderId": order_id})
                                kyc_ts = str(int(time.time() * 1000))
                                kyc_param = kyc_ts + api_key + recv_window + kyc_payload_str
                                kyc_sig = hmac.new(bytes(api_secret, "utf-8"), kyc_param.encode("utf-8"), hashlib.sha256).hexdigest()
                                kyc_headers = {'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': kyc_sig, 'X-BAPI-TIMESTAMP': kyc_ts, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json'}
                                kyc_res = requests.post(kyc_url, headers=kyc_headers, data=kyc_payload_str, proxies=services.PROXIES, timeout=5).json()
                                if str(kyc_res.get('retCode', kyc_res.get('ret_code'))) == "0":
                                    kyc_info = kyc_res.get('result', {})
                                    item['kycCountryCode'] = kyc_info.get('kycCountryCode', 'N/A')
                                    recentFinishCount, recentTradeAmount = int(kyc_info.get('recentFinishCount', 0)), float(kyc_info.get('recentTradeAmount', 0))
                                    totalFinishCount, totalTradeAmount = int(kyc_info.get('totalFinishCount', 0)), float(kyc_info.get('totalTradeAmount', 0))
                                    avg_30d = (recentTradeAmount / recentFinishCount) if recentFinishCount > 0 else 0
                                    avg_total = (totalTradeAmount / totalFinishCount) if totalFinishCount > 0 else 0
                                    warning = 0
                                    if str(item.get('side')) == '1':
                                        if current_usdt >= scam_min_usdt:
                                            if totalTradeAmount > scam_exempt_z: warning = 0
                                            elif totalTradeAmount > scam_exempt_volume and avg_total > scam_exempt_avg: warning = 0
                                            else:
                                                if avg_30d < scam_history_usdt or avg_total < scam_history_usdt:
                                                    base_avg = (avg_30d + avg_total) / 2
                                                    if current_usdt >= (base_avg * (scam_spike_percent_tier2 / 100.0)): warning = 2
                                                    elif current_usdt >= (base_avg * (scam_spike_percent / 100.0)): warning = 1
                                    item['stats_avg_30d'] = avg_30d
                                    item['stats_avg_total'] = avg_total
                                    item['stats_total_trade'] = totalTradeAmount
                                    item['stats_warning'] = warning
                                    item['needs_cache_update'] = True
                                else: item['kycCountryCode'] = 'N/A'
                            else: item['kycCountryCode'] = 'N/A'
                        except: item['kycCountryCode'] = 'Lỗi'
                    return item
                
                with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
                    return list(executor.map(process_item, items))
        except: pass
        return []

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        for res in executor.map(fetch_for_account, accounts): all_orders.extend(res)
        
    all_orders.sort(key=lambda x: int(x.get('createDate', 0)), reverse=True)
    wp_data = services.fetch_wp_market_config()
    market_prices_dict = {}
    
    for order in all_orders:
        oid, currency = str(order.get('id')), order.get('currencyId')
        cached = kyc_cache_dict.get(oid)
        if cached and cached.get('stats') and cached['stats'].get('suggested_prices'):
            order['suggested_prices'] = cached['stats']['suggested_prices']
        else:
            if currency not in market_prices_dict:
                market_prices_dict[currency] = []
                fiat_configs = [cfg for cfg in wp_data if cfg['fiat'].upper() == currency.upper()]
                for cfg in fiat_configs:
                    res = services.get_optimal_price_data(currency, cfg['payments_active'])
                    if res: market_prices_dict[currency].append({'payments': " | ".join(cfg['payments_active']) if cfg['payments_active'] else "Tất cả", 'buy': res['buy_price'], 'sell': res['sell_price']})
            order['suggested_prices'] = market_prices_dict.get(currency, [])
            order['needs_cache_update'] = True

    try:
        setting = Setting.query.first()
        threshold, min_execute_rate, n_val, pct_val, global_alert_threshold = (setting.min_max_diff if setting else 0.0), (setting.min_execute_rate if setting else 0.0), (setting.outlier_n if setting and setting.outlier_n else 3.0), (setting.outlier_percent if setting and setting.outlier_percent else 0.1), (setting.alert_threshold if setting and setting.alert_threshold is not None else 0.5)
    except: threshold, min_execute_rate, n_val, pct_val, global_alert_threshold = 0.0, 0.0, 3.0, 0.1, 0.5
    finally: db.session.commit() 
    
    prev_prices_dict = {}
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT order_id, prev_expected_sell_price FROM pending_order_prices")).fetchall()
            for r in rows: prev_prices_dict[str(r[0])] = r[1]
    except: pass

    new_prices_to_save = {}

    for order in all_orders:
        if str(order.get('side')) != '0': continue
        price_val, order_fiat_amount, target_margin = float(order.get('price', 0)), float(order.get('amount', 0)), float(order.get('target_margin', 0))
        
        if price_val > 0 and target_margin > 0 and target_margin < 200:
            currency = order.get('currencyId')
            m_val = target_margin / 100.0
            curr_cfg = margin_configs.get(currency, {})
            max_top_sell, margin_share_pct = curr_cfg.get('max_top_sell', 5), curr_cfg.get('margin_share_pct', 50.0)
            
            payment_name = order.get('payment_method_name')
            pending_payments_list = [p.strip() for p in payment_name.split(',')] if payment_name and payment_name not in ["Chưa chọn", "Không rõ", "Lỗi PTTT"] else []
            expanded_payments_list = set()
            if pending_payments_list:
                for cfg in wp_data:
                    if cfg['fiat'].upper() == currency.upper():
                        if any(p in cfg['payments_mapped'] for p in pending_payments_list):
                            for active_p in cfg['payments_active']: expanded_payments_list.add(active_p)
                if not expanded_payments_list: expanded_payments_list = set(pending_payments_list)
            expanded_payments_list = list(expanded_payments_list)

            q = P2PData.query.filter_by(currency=currency, side='1')
            if min_execute_rate > 0: q = q.filter(cast(P2PData.recent_execute_rate, Float) >= min_execute_rate)
            raw_sell_items = q.order_by(cast(P2PData.price, Float).asc()).all()
            
            sell_items = []
            for item in raw_sell_items:
                if order_fiat_amount > 0:
                    try:
                        if order_fiat_amount < float(str(item.min_amount).replace(',', '').strip()) or order_fiat_amount > float(str(item.max_amount).replace(',', '').strip()): continue
                    except: continue
                if expanded_payments_list:
                    ad_payments = [p.strip() for p in str(item.payments).split(',')]
                    if not any(pp in ad_payments for pp in expanded_payments_list): continue 
                try:
                    price_val_item, min_a, max_a = float(str(item.price).replace(',', '').strip()), float(str(item.min_amount).replace(',', '').strip()), float(str(item.max_amount).replace(',', '').strip())
                    if price_val_item > 0 and threshold > 0 and ((max_a / price_val_item) - (min_a / price_val_item)) < threshold: continue
                except: pass
                sell_items.append(item)
            
            sell_outlier = services.is_outlier(sell_items, n_val, pct_val)
            valid_sell = [item for i, item in enumerate(sell_items) if not (i == 0 and sell_outlier)]
            sell_max_decimals = 0
            for item in valid_sell:
                p_str = str(item.price).strip()
                if '.' in p_str: sell_max_decimals = max(sell_max_decimals, len(p_str.split('.')[1].rstrip('0')))
            sell_tick = 10 ** (-sell_max_decimals) if sell_max_decimals > 0 else 1

            N_sell = min(len(valid_sell), max_top_sell)
            opt_sell, sell_rank = 0, len(valid_sell) + 1
            if N_sell >= 2:
                gaps = [{'gap': round(abs(float(valid_sell[i].price) - float(valid_sell[i-1].price)), 10), 'idx': i, 'prev': float(valid_sell[i-1].price), 'curr': float(valid_sell[i].price)} for i in range(1, N_sell)]
                best_gap = max(gaps, key=lambda x: x['gap'])
                opt_sell = best_gap['curr'] - sell_tick
                if opt_sell < best_gap['prev']: opt_sell = best_gap['prev']
                sell_rank = best_gap['idx'] + 1
            elif N_sell == 1: opt_sell, sell_rank = float(valid_sell[0].price), 1

            min_required_sell = price_val * (m_val + math.sqrt(m_val**2 + 1))
            orig_sell_rank = sell_rank
            margin_before_boost = (((opt_sell**2) - (price_val**2)) / (2 * opt_sell * price_val)) * 100 if (opt_sell * price_val) > 0 else 0
            margin_used, is_boosted_val, boost_log_str = 0.0, False, ""

            if opt_sell > 0:
                if margin_before_boost < target_margin:
                    opt_sell, sell_rank, competitor_price = min_required_sell, len(valid_sell) + 1, None
                    for i, s in enumerate(valid_sell):
                        if opt_sell <= float(s.price):
                            sell_rank, competitor_price = i + 1, float(s.price)
                            break
                    if competitor_price is not None:
                        if competitor_price - sell_tick >= min_required_sell: opt_sell = competitor_price - sell_tick
                    boost_log_str = f"Khoảng trống dự kiến bị lỗ. Lùi về giá an toàn (dí sát mức {competitor_price if competitor_price else 'cuối'}) để chốt Lãi TC. Lợi nhuận lý thuyết: {target_margin:.2f}%"
                else:
                    if margin_before_boost > target_margin and margin_share_pct > 0:
                        min_accepted_margin = margin_before_boost - ((margin_before_boost - target_margin) * (margin_share_pct / 100.0))
                        sell_locked, sell_fail_msg = (sell_rank <= 1), ""
                        while not sell_locked:
                            target_rank = sell_rank - 1
                            if target_rank < 1:
                                sell_locked = True
                                continue
                            opt_sell_test = float(valid_sell[target_rank - 1].price) - sell_tick
                            test_margin = (((opt_sell_test**2) - (price_val**2)) / (2 * opt_sell_test * price_val)) * 100 if opt_sell_test > 0 else 0
                            if test_margin >= min_accepted_margin:
                                opt_sell, sell_rank = opt_sell_test, target_rank
                                if sell_rank == 1: sell_locked = True
                            else:
                                sell_locked, sell_fail_msg = True, f"Cần {margin_before_boost - test_margin:.3f}% quỹ để lên Top {target_rank}"
                        final_margin_calc = (((opt_sell**2) - (price_val**2)) / (2 * opt_sell * price_val)) * 100 if (opt_sell * price_val) > 0 else 0
                        if margin_before_boost > final_margin_calc: margin_used, is_boosted_val = margin_before_boost - final_margin_calc, True
                        boost_log_str = f"Giữ nguyên Top {sell_rank} ({sell_fail_msg})" if sell_rank == orig_sell_rank and sell_rank > 1 else (f"Đã ở Top 1." if sell_rank == orig_sell_rank else f"Sử dụng quỹ trích xuất leo lên Top {sell_rank} ({sell_fail_msg}).")
                    else: boost_log_str = f"Lợi nhuận vừa đủ. Giữ nguyên Top {sell_rank} hiện tại."
            else:
                opt_sell, sell_rank, boost_log_str = min_required_sell, 1, "Bảng Bán không có đối thủ nào thỏa mãn Số lượng Fiat của đơn này. Đặt theo Lãi TC."

            order_id = str(order['id'])
            prev_price = prev_prices_dict.get(order_id, 0.0)
            change_pct = ((opt_sell - prev_price) / prev_price * 100) if prev_price > 0 and opt_sell > 0 else 0.0
            
            curr_alert_thresh = curr_cfg.get('alert_threshold')
            if curr_alert_thresh is None or curr_alert_thresh <= 0: curr_alert_thresh = global_alert_threshold
            
            order['prev_expected_sell_price'] = prev_price
            order['sell_change_pct'] = round(change_pct, 3)
            order['sell_alert'] = True if (prev_price > 0 and abs(change_pct) >= curr_alert_thresh) else False
            
            if opt_sell > 0: new_prices_to_save[order_id] = opt_sell

            order['expected_sell_price'], order['filtered_rank'] = opt_sell, sell_rank
            order['actual_margin'] = (((opt_sell**2) - (price_val**2)) / (2 * opt_sell * price_val)) * 100 if (opt_sell * price_val) > 0 else 0
            order['is_boosted'], order['margin_used'], order['old_margin'], order['orig_sell_rank'], order['boost_reason'] = is_boosted_val, margin_used, margin_before_boost, orig_sell_rank, boost_log_str
            
            raw_sell_rank = 1
            for s in P2PData.query.filter_by(currency=currency, side='1').order_by(cast(P2PData.price, Float).asc()).all():
                if opt_sell <= float(s.price): break
                raw_sell_rank += 1
            order['raw_rank'] = raw_sell_rank
            
            competitors_list = [{"advertiser": c.advertiser, "price": float(c.price), "min_amount": float(str(c.min_amount).replace(',', '').strip()) if c.min_amount else 0, "max_amount": float(str(c.max_amount).replace(',', '').strip()) if c.max_amount else 0, "payments": c.payments, "is_me": False} for c in valid_sell[:sell_rank + 1]]
            my_fake_ad = {"advertiser": "⭐��� QUẢNG CÁO GIẢ ĐỊNH CỦA BẠN ⭐⭐", "price": opt_sell, "min_amount": order_fiat_amount, "max_amount": order_fiat_amount, "payments": ", ".join(expanded_payments_list) if expanded_payments_list else "Bank Transfer", "is_me": True}
            
            if sell_rank - 1 < len(competitors_list): competitors_list.insert(sell_rank - 1, my_fake_ad)
            else: competitors_list.append(my_fake_ad)
                
            for idx, comp in enumerate(competitors_list): comp['display_rank'] = idx + 1
            order['competitor_table'] = competitors_list

    try:
        curr_time = time.time()
        new_kycs = {str(o['id']): {'kyc': o['kycCountryCode'], 'stats': {'avg_30d': o.get('stats_avg_30d', 0), 'avg_total': o.get('stats_avg_total', 0), 'total_trade': o.get('stats_total_trade', 0), 'warning': o.get('stats_warning', 0), 'suggested_prices': o.get('suggested_prices', [])}} for o in all_orders if o.get('needs_cache_update') and o.get('kycCountryCode') not in ['Lỗi', 'N/A']}
        
        for _ in range(5):
            try:
                with db.engine.connect() as conn:
                    for oid, price in new_prices_to_save.items(): conn.execute(text("INSERT OR REPLACE INTO pending_order_prices (order_id, prev_expected_sell_price, updated_at) VALUES (:oid, :price, :ts)"), {"oid": oid, "price": price, "ts": curr_time})
                    conn.execute(text("DELETE FROM pending_order_prices WHERE updated_at < :old"), {"old": curr_time - 86400 * 2})
                    if new_kycs:
                        for oid, data in new_kycs.items(): conn.execute(text("INSERT OR REPLACE INTO order_kyc_cache (order_id, kyc_country_code, extra_stats, updated_at) VALUES (:oid, :kyc, :stats, :ts)"), {"oid": oid, "kyc": data['kyc'], "stats": json.dumps(data['stats']), "ts": curr_time})
                        conn.execute(text("DELETE FROM order_kyc_cache WHERE updated_at < :old"), {"old": curr_time - 86400 * 2})
                    conn.commit()
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(1)
                else: break
    except Exception: pass

    db.session.commit() 
    return all_orders