import time
import datetime
import json
import hmac
import hashlib
import requests
import concurrent.futures
from flask import jsonify, request
from sqlalchemy import text
from extensions import db
import services
from routes import main_bp
from auto_ads_utils import get_auto_ads_conn, ORDER_STATUS_MAP, fmt_num

@main_bp.route('/get_auto_ads_list', methods=['GET'])
def get_auto_ads_list():
    try:
        from payment_methods import PAYMENT_METHODS
    except ImportError:
        PAYMENT_METHODS = {}
    
    group_name = "bb10"
    accounts = []
    
    all_groups = []
    try:
        with db.engine.connect() as conn:
            res = conn.execute(text("SELECT DISTINCT group_name FROM accounts_cache WHERE group_name IS NOT NULL"))
            all_groups = sorted([r[0] for r in res.fetchall() if r[0]])
    except Exception as e:
        all_groups = ['bb1', 'bb2', 'bb10', 'sp1', 'sp2']
        
    assigned_map = {}
    try:
        with get_auto_ads_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS assigned_orders (order_id TEXT PRIMARY KEY, fiat TEXT, fiat_amt TEXT, token_amt TEXT, group_name TEXT, created_at REAL)")
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN is_confirmed INTEGER DEFAULT 0")
            except: pass
            try: conn.execute("ALTER TABLE assigned_orders ADD COLUMN sell_ad_id TEXT")
            except: pass
            
            cursor = conn.cursor()
            cursor.execute("SELECT order_id, group_name, is_confirmed, sell_ad_id FROM assigned_orders")
            for r in cursor.fetchall():
                is_conf = int(r[2]) if len(r) > 2 and r[2] is not None else 0
                sell_ad_id = str(r[3]) if len(r) > 3 and r[3] else ""
                assigned_map[r[0]] = {'group': r[1], 'is_confirmed': is_conf, 'sell_ad_id': sell_ad_id}
    except:
        pass

    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT accounts_json FROM auto_ads_accounts WHERE group_name=?", (group_name,))
            row = cursor.fetchone()
            if row:
                accounts = json.loads(row[0])
    except: pass
        
    if not accounts:
        return jsonify({"status": "error", "message": "Chưa có danh sách tài khoản. Hãy bấm Làm mới ngay."})
        
    wp_configs = services.fetch_wp_market_config(force=False)
    
    for cfg in wp_configs:
        try:
            opt_data = services.get_optimal_price_data(cfg['fiat'].upper(), cfg['payments_active'])
            if opt_data:
                cfg['opt_buy_price'] = opt_data.get('buy_price', 'N/A')
                cfg['opt_sell_price'] = opt_data.get('sell_price', 'N/A')
            else:
                cfg['opt_buy_price'] = cfg['opt_sell_price'] = 'N/A'
        except:
            cfg['opt_buy_price'] = cfg['opt_sell_price'] = 'N/A'
    
    roles = {}
    db_settings = {}
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT email, role FROM account_roles")
            for r in cursor.fetchall():
                roles[r[0]] = r[1]
                
            cursor.execute("CREATE TABLE IF NOT EXISTS ad_settings (config_key TEXT PRIMARY KEY, data TEXT)")
            cursor.execute("SELECT config_key, data FROM ad_settings")
            for row in cursor.fetchall():
                db_settings[row[0]] = json.loads(row[1])
    except Exception as e:
        pass
    
    all_ads_raw = []
    all_pending_orders = []
    
    def fetch_for_acc_ads_and_orders(acc):
        ads = services.fetch_personal_ads(acc['api_key'], acc['api_secret'], acc['email'])
        if ads is None: ads = []
        for ad in ads:
            ad['email'] = acc['email']
            
        pending_orders = []
        try:
            url_list = services.BASE_URL + "/v5/p2p/order/pending/simplifyList"
            timestamp = str(int(time.time() * 1000))
            recv_window = "5000"
            payload_str = json.dumps({"page": 1, "size": 30})
            param_str = timestamp + acc['api_key'] + recv_window + payload_str
            signature = hmac.new(bytes(acc['api_secret'], "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
            headers = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': signature, 'X-BAPI-TIMESTAMP': timestamp, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json' }
            
            res = requests.post(url_list, headers=headers, data=payload_str, proxies=services.PROXIES, timeout=10).json()
            if str(res.get("retCode", res.get("ret_code"))) == "0":
                items = res.get("result", {}).get("items", [])
                for itm in items:
                    order_id = str(itm.get("id"))
                    url_info = services.BASE_URL + "/v5/p2p/order/info"
                    ts2 = str(int(time.time() * 1000))
                    payload_info = json.dumps({"orderId": order_id})
                    param_info = ts2 + acc['api_key'] + recv_window + payload_info
                    sig_info = hmac.new(bytes(acc['api_secret'], "utf-8"), param_info.encode("utf-8"), hashlib.sha256).hexdigest()
                    headers_info = { 'X-BAPI-API-KEY': acc['api_key'], 'X-BAPI-SIGN': sig_info, 'X-BAPI-TIMESTAMP': ts2, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json' }
                    
                    res_info = requests.post(url_info, headers=headers_info, data=payload_info, proxies=services.PROXIES, timeout=10).json()
                    if str(res_info.get("retCode", res_info.get("ret_code"))) == "0":
                        info_data = res_info.get("result", {})
                        info_data['account_email'] = acc.get('email', '')
                        info_data['account_group'] = group_name
                        pending_orders.append(info_data)
        except Exception as e:
            pass
            
        return ads, pending_orders
        
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(fetch_for_acc_ads_and_orders, acc) for acc in accounts]
        for future in concurrent.futures.as_completed(futures):
            try:
                ads, orders = future.result()
                all_ads_raw.extend(ads)
                all_pending_orders.extend(orders)
            except: pass

    seen_order_ids = set()
    unique_pending_orders = []
    for o in all_pending_orders:
        o_id = str(o.get('id', ''))
        if o_id and o_id not in seen_order_ids:
            seen_order_ids.add(o_id)
            unique_pending_orders.append(o)
    all_pending_orders = unique_pending_orders

    formatted_ads = []
    for ad in all_ads_raw:
        if str(ad.get('status', '')) != '10':
            continue

        email = ad.get('email', '')
        side = str(ad.get('side', ''))
        acc_role = roles.get(email, 'none')
        
        if acc_role == 'buy' and side == '1': continue
        if acc_role == 'sell' and side == '0': continue

        raw_pays = ad.get('payments', [])
        mapped_pays = [PAYMENT_METHODS.get(str(p), str(p)) for p in raw_pays] if isinstance(raw_pays, list) else []
                
        update_ts = str(ad.get('updateDate', '0'))
        time_str = "N/A"
        if update_ts != '0':
            try:
                utc7 = datetime.datetime.utcfromtimestamp(int(update_ts) / 1000.0) + datetime.timedelta(hours=7)
                time_str = utc7.strftime('%d/%m/%Y %H:%M:%S')
            except: pass
            
        formatted_ads.append({
            'id': str(ad.get('id', '')),
            'email': email,
            'fiat': str(ad.get('currencyId', 'VND')).upper(),
            'token': str(ad.get('tokenId', 'USDT')),
            'side': side,
            'status': str(ad.get('status', '')),
            'price': fmt_num(ad.get('price', '0')),
            'last_qty': fmt_num(ad.get('lastQuantity', '0')),
            'frozen_qty': fmt_num(ad.get('frozenQuantity', '0')),
            'min_amt': fmt_num(ad.get('minAmount', '0')),
            'max_amt': fmt_num(ad.get('maxAmount', '0')),
            'mapped_pays_list': mapped_pays,
            'pays_str': ", ".join(mapped_pays) if mapped_pays else str(raw_pays),
            'time_str': time_str,
            'remark': str(ad.get('remark', '')),
            'paymentPeriod': str(ad.get('paymentPeriod', '30')),
            'tradingPreferenceSet': ad.get('tradingPreferenceSet', {})
        })

    matched_ad_ids = set()
    ad_to_config = {}
    
    for side_code in ['0', '1']:
        for cfg in wp_configs:
            cfg_fiat = cfg.get('fiat', '').upper()
            cfg_pays = cfg.get('payments_mapped', [])
            cfg_pays_set = set(cfg_pays)
            config_key = f"{side_code}_{cfg_fiat}_{'-'.join(sorted(cfg_pays))}"
            
            for ad in formatted_ads:
                if ad['side'] != side_code: continue
                if ad['id'] in matched_ad_ids: continue
                
                ad_pays_set = set(ad['mapped_pays_list'])
                if ad['fiat'] == cfg_fiat and (not cfg_pays_set or len(ad_pays_set.intersection(cfg_pays_set)) > 0):
                    ad_to_config[ad['id']] = (config_key, side_code)
                    matched_ad_ids.add(ad['id'])

    try:
        with get_auto_ads_conn() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS ad_config_mapping (item_id TEXT PRIMARY KEY, config_key TEXT, side TEXT)")
            for aid, (ckey, sde) in ad_to_config.items():
                conn.execute("INSERT OR REPLACE INTO ad_config_mapping (item_id, config_key, side) VALUES (?, ?, ?)", (aid, ckey, sde))
            conn.commit()
    except Exception as e:
        pass

    db_ad_mapping = {}
    try:
        with get_auto_ads_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT item_id, config_key, side FROM ad_config_mapping")
            for row in cursor.fetchall():
                db_ad_mapping[row[0]] = (row[1], row[2])
    except: pass

    orders_by_ad = {}
    orphaned_orders = {'0': {}, '1': {}}
    unmatched_orders = []

    for o in all_pending_orders:
        ad_id = str(o.get('itemId', ''))
        
        if ad_id in matched_ad_ids:
            if ad_id not in orders_by_ad: orders_by_ad[ad_id] = []
            orders_by_ad[ad_id].append(o)
            
        elif ad_id in db_ad_mapping:
            ckey, sde = db_ad_mapping[ad_id]
            if ckey not in orphaned_orders[sde]: orphaned_orders[sde][ckey] = []
            orphaned_orders[sde][ckey].append(o)
            
        else:
            active_unmatched = False
            for ad in formatted_ads:
                if ad['id'] == ad_id and ad['id'] not in matched_ad_ids:
                    if ad_id not in orders_by_ad: orders_by_ad[ad_id] = []
                    orders_by_ad[ad_id].append(o)
                    active_unmatched = True
                    break
            if not active_unmatched:
                unmatched_orders.append(o)

    html_blocks = ""

    for side_code, side_title, side_color in [('0', 'MUA (BUY)', 'success'), ('1', 'BÁN (SELL)', 'danger')]:
        html_blocks += f"""
        <div class="px-3 py-3 border-bottom d-flex align-items-center" style="background-color: var(--bs-{side_color}-bg-subtle, #f8f9fa); border-left: 5px solid var(--bs-{side_color});">
            <h6 class="mb-0 fw-bold text-{side_color} d-inline-block">DANH SÁCH QUẢNG CÁO {side_title}</h6>
            <div id="ad-action-msg-{side_code}" class="ms-3 d-inline-block"></div>
        </div>
        <div class="table-responsive mb-4">
            <table class="table table-bordered table-hover align-middle mb-0 text-start">
                <thead class="table-light text-secondary text-center" style="font-size: 0.85rem; white-space: nowrap;">
                    <tr>
                        <th class="py-3 px-2 bg-light" style="width: 12%; min-width: 150px; max-width: 250px;">Tiền tệ & PTTT</th>
                        <th class="py-3 px-3">Tài khoản</th>
                        <th class="py-3">Mã QC (ID)</th>
                        <th class="py-3">Loại</th>
                        <th class="py-3">Giá</th>
                        <th class="py-3">Số lượng (Còn/Băng)</th>
                        <th class="py-3">Hạn mức (Min-Max)</th>
                        <th class="py-3">Thanh toán thực tế</th>
                        <th class="py-3">Cập nhật</th>
                        <th class="py-3">Trạng thái</th>
                    </tr>
                </thead>
        """

        for idx, cfg in enumerate(wp_configs):
            cfg_fiat = cfg.get('fiat', '').upper()
            cfg_pays = cfg.get('payments_mapped', [])
            config_key = f"{side_code}_{cfg_fiat}_{'-'.join(sorted(cfg_pays))}"
            
            user_settings = db_settings.get(config_key, {
                "qty_usdt": "2000", "min_usdt": "50", "max_usdt": "2000", "paymentPeriod": "30", "remark": "",
                "auto_create": False, "auto_interval": 5,
                "tradingPreferenceSet": {
                    "hasUnPostAd": "0", "isKyc": "1", "isEmail": "1", "isMobile": "1",
                    "hasRegisterTime": "0", "registerTimeThreshold": "15", "orderFinishNumberDay30": "5",
                    "completeRateDay30": "50", "hasOrderFinishNumberDay30": "0", "hasCompleteRateDay30": "0"
                }
            })
            
            user_settings['paymentPeriod'] = "30"
            if 'tradingPreferenceSet' not in user_settings:
                user_settings['tradingPreferenceSet'] = {}
            user_settings['tradingPreferenceSet']['isKyc'] = "1"
            user_settings['tradingPreferenceSet']['isEmail'] = "1"
            user_settings['tradingPreferenceSet']['isMobile'] = "1"
            user_settings['tradingPreferenceSet'].pop('nationalLimit', None)
            
            is_auto_create = user_settings.get('auto_create', False)
            auto_create_checked = "checked" if is_auto_create else ""
            auto_interval = user_settings.get('auto_interval', 5)
            
            settings_json_str = json.dumps(user_settings).replace("'", "\\'").replace('"', '&quot;')
            
            cfg_matched_ads = [ad for ad in formatted_ads if ad['side'] == side_code and ad['id'] in matched_ad_ids and ad_to_config[ad['id']][0] == config_key]
            cfg_orphaned_orders = orphaned_orders[side_code].get(config_key, [])
            
            config_pending_sum = sum(float(po.get('quantity', 0)) for ad in cfg_matched_ads for po in orders_by_ad.get(ad['id'], []))
            config_pending_sum += sum(float(po.get('quantity', 0)) for po in cfg_orphaned_orders)
            max_usdt_configured = user_settings.get('qty_usdt', "2000")
            
            pays_badges = "".join([f'<span class="badge bg-white text-dark border me-1 mb-1 shadow-sm" style="font-weight: 500;">{p}</span>' for p in cfg_pays])
            btn_setting = f'''<button class="btn btn-sm btn-outline-secondary py-0 px-2 ms-2 fw-bold" style="font-size:0.75rem" onclick="openSettingsModal('{config_key}', '{settings_json_str}')" title="Cấu hình Auto">⚙ Cấu hình</button>'''
            
            if side_code == '0':
                opt_price = cfg.get('opt_buy_price', 'N/A')
                clean_price_str = str(opt_price).replace(',', '') if opt_price != 'N/A' else '0'
                pays_json_str = json.dumps(cfg_pays).replace('"', '&quot;')
                
                btn_create = f'<button id="btn-create-0-{config_key}" class="btn btn-sm btn-success shadow-sm w-100 mt-2 fw-bold" onclick="createAd(this)" data-fiat="{cfg_fiat}" data-price="{clean_price_str}" data-pays=\'{pays_json_str}\' data-pending-usdt="{config_pending_sum}" data-max-usdt="{max_usdt_configured}" data-idx="{idx}">Tạo QC Mua</button>'
                
                auto_create_switch = f'''
                <div class="d-flex align-items-center justify-content-between mt-2 mb-0 bg-white border rounded py-1 px-2 shadow-sm" title="Tự động Sửa Giá">
                    <div class="form-check form-switch m-0 p-0 d-flex align-items-center">
                        <input class="form-check-input ms-0 me-2" type="checkbox" id="auto-create-{config_key}" onchange="toggleAutoUpdate('{config_key}', this.checked)" {auto_create_checked}>
                        <label class="form-check-label text-success fw-bold user-select-none" style="font-size:0.75rem; cursor:pointer;" for="auto-create-{config_key}">Auto Sửa Giá</label>
                    </div>
                    <div class="input-group input-group-sm" style="width: 75px;" title="Chu kỳ (phút)">
                        <input type="number" id="auto-interval-{config_key}" class="form-control text-center fw-bold p-1" style="font-size: 0.75rem;" value="{auto_interval}" min="1" onchange="changeAutoInterval('{config_key}', this.value)">
                        <span class="input-group-text p-1" style="font-size: 0.75rem;">p</span>
                    </div>
                </div>
                '''
                opt_price_html = f'<div class="mt-2 w-100"><span id="ref-price-0-{config_key}" class="badge bg-success-subtle text-success border border-success-subtle shadow-sm w-100 text-start px-2 py-2" style="font-size:0.85rem;">Giá tham khảo: {opt_price}</span>{btn_create}{auto_create_switch}</div>'
            else:
                opt_price = cfg.get('opt_sell_price', 'N/A')
                clean_price_str = str(opt_price).replace(',', '') if opt_price != 'N/A' else '0'
                pays_json_str = json.dumps(cfg_pays).replace('"', '&quot;')
                
                btn_create_sell = f'<button class="btn btn-sm btn-danger shadow-sm w-100 mt-2 fw-bold" onclick="createSellAdForConfirmed(this)" data-config="{config_key}" data-fiat="{cfg_fiat}" data-price="{clean_price_str}" data-pays=\'{pays_json_str}\' data-idx="{idx}">Tạo QC Bán</button>'
                opt_price_html = f'<div class="mt-2 w-100">{btn_create_sell}<div id="sell-msg-{config_key}" class="mt-2"></div></div>'
            
            left_col_content = f'<div class="d-flex flex-wrap align-items-center mb-1"><span class="badge bg-primary shadow-sm px-2 py-1">{cfg_fiat}</span>{btn_setting}</div><div class="d-flex flex-wrap mt-2">{pays_badges}</div>{opt_price_html}'
            
            rowspan = 0
            if not cfg_matched_ads and not cfg_orphaned_orders:
                rowspan = 1
            else:
                for ad in cfg_matched_ads:
                    rowspan += 1 + len(orders_by_ad.get(ad['id'], []))
                rowspan += len(cfg_orphaned_orders)
            
            left_td = f'<td rowspan="{rowspan}" class="bg-light border-end px-2 py-3 align-middle" style="min-width: 170px;">{left_col_content}</td>'

            html_blocks += f'<tbody id="tbody-{side_code}-{idx}">'

            if not cfg_matched_ads and not cfg_orphaned_orders: 
                html_blocks += f'<tr id="empty-row-{side_code}-{idx}">{left_td}<td colspan="9" class="text-muted small py-3 px-3 text-center"><i>Không có quảng cáo {side_title} nào.</i></td></tr>'
            else:
                is_first_row = True
                
                for ad in cfg_matched_ads:
                    type_str = '<span class="badge bg-success shadow-sm px-3 py-1">Mua</span>' if ad['side'] == '0' else '<span class="badge bg-danger shadow-sm px-3 py-1">Bán</span>'
                    status_html = '<span class="text-success fw-bold">Online</span>'
                    
                    remark_safe = ad['remark'].replace("'", "\\'").replace('"', '&quot;').replace('\n', ' ')
                    period_val = ad['paymentPeriod']
                    pref_str = json.dumps(ad['tradingPreferenceSet']).replace("'", "\\'").replace('"', '&quot;')
                    
                    btn_detail = f'''<button class="btn btn-sm btn-outline-info py-0 px-2 ms-1" onclick="showAdDetails('{remark_safe}', '{period_val}', '{pref_str}')" title="Xem chi tiết">Chi tiết</button>'''
                    btn_del = f'''<button class="btn btn-sm btn-outline-danger py-0 px-2 ms-1" onclick="removeAd(this, '{ad["id"]}', '{ad["email"]}', {ad['side']})" title="Xóa quảng cáo">Xóa</button>'''
                    
                    status_html += " " + btn_detail + " " + btn_del
                    
                    tr_start = f'<tr data-ad-id="{ad["id"]}">{left_td}' if is_first_row else f'<tr data-ad-id="{ad["id"]}">'
                    is_first_row = False
                    
                    html_blocks += f"""
                    {tr_start}
                        <td class="fw-bold text-dark px-3 align-middle">{ad['email']}</td>
                        <td class="text-secondary align-middle" style="font-size: 0.85rem;">{ad['id']}</td>
                        <td class="align-middle">{type_str}</td>
                        <td class="text-primary fw-bold text-nowrap align-middle">{ad['price']} <span class="text-muted" style="font-size:0.8rem">{ad['fiat']}</span></td>
                        <td class="text-dark text-nowrap align-middle"><span class="fw-bold">{ad['last_qty']}</span> <small class="text-muted">/ {ad['frozen_qty']} {ad['token']}</small></td>
                        <td class="text-muted text-nowrap align-middle" style="font-size: 0.85rem;">{ad['min_amt']} - {ad['max_amt']}</td>
                        <td class="text-muted fw-bold align-middle" style="font-size: 0.85rem; max-width: 250px; white-space: normal;">{ad['pays_str']}</td>
                        <td class="text-dark text-nowrap align-middle" style="font-size: 0.85rem;">{ad['time_str']}</td>
                        <td class="align-middle">{status_html}</td>
                    </tr>
                    """
                    
                    if ad['id'] in orders_by_ad:
                        for po_idx, po in enumerate(orders_by_ad[ad['id']]):
                            st = str(po.get('status', ''))
                            st_text = ORDER_STATUS_MAP.get(st, f'Unknown ({st})')
                            c_date = po.get('createDate', '0')
                            o_time = "N/A"
                            if c_date != '0':
                                try: o_time = (datetime.datetime.utcfromtimestamp(int(c_date)/1000) + datetime.timedelta(hours=7)).strftime('%d/%m/%Y %H:%M:%S')
                                except: pass
                            f_amt = fmt_num(po.get('amount', '0'))
                            f_cur = po.get('currencyId', '')
                            t_amt = fmt_num(po.get('quantity', '0'))
                            t_id = po.get('tokenId', '')
                            o_id = po.get('id', '')
                            acc_email = po.get('account_email', ad['email'])
                            acc_group = po.get('account_group', group_name)
                            
                            conf_pay_term = po.get('confTerm') or po.get('confirmedPayTerm') or {}
                            pay_term_list = po.get('termList') or po.get('paymentTermList') or []
                            
                            p_type_numeric = '0'
                            p_name = po.get('paymentMethodName') or po.get('paymentName') or ''

                            if isinstance(conf_pay_term, dict):
                                if conf_pay_term.get('paymentType'):
                                    p_type_numeric = str(conf_pay_term.get('paymentType'))
                                if not p_name and conf_pay_term.get('paymentConfigVo'):
                                    p_name = conf_pay_term['paymentConfigVo'].get('paymentName', '')
                                    
                            if (not p_type_numeric or p_type_numeric == '0') and isinstance(pay_term_list, list) and len(pay_term_list) > 0 and isinstance(pay_term_list[0], dict):
                                p_type_numeric = str(pay_term_list[0].get('paymentType', '0'))
                                if not p_name and pay_term_list[0].get('paymentConfigVo'):
                                    p_name = pay_term_list[0]['paymentConfigVo'].get('paymentName', '')
                                    
                            if not p_type_numeric or p_type_numeric == '0':
                                p_type_numeric = str(po.get('paymentType', '0'))
                                
                            if not p_name and p_type_numeric != '0':
                                p_name = PAYMENT_METHODS.get(p_type_numeric, p_type_numeric)

                            if not p_name or p_name == '0':
                                p_name = 'N/A'
                                
                            p_html = f'<div class="text-dark fw-bold mb-1" data-ptype="{p_type_numeric}"><span class="badge bg-light text-dark border shadow-sm">{p_name}</span></div>'
                            
                            assign_info = assigned_map.get(o_id, {})
                            current_g = assign_info.get('group', "") if isinstance(assign_info, dict) else assign_info
                            is_conf = assign_info.get('is_confirmed', 0) if isinstance(assign_info, dict) else 0
                            
                            confirm_badge = '<span style="color: #0f5132; font-weight: bold; background-color: #d1e7dd; border: 1px solid #badbcc; padding: 3px 8px; border-radius: 6px; font-size: 11px; margin-left: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.05); display: inline-flex; align-items: center;"><i class="fas fa-check-circle me-1"></i>Đã XN</span>' if is_conf else ''
                            
                            assign_html = ""
                            if side_code == '0':
                                opts = "".join([f'<option value="{g}" {"selected" if g == current_g else ""}>{g.upper()}</option>' for g in all_groups])
                                assign_html = f"""
                                <div class="d-flex align-items-center justify-content-end h-100">
                                    <select id="assign-group-{o_id}" class="form-select form-select-sm border-primary shadow-sm me-2 text-primary fw-bold" style="width: 100px; font-size: 0.8rem;">
                                        <option value="">- Chọn -</option>
                                        {opts}
                                    </select>
                                    <button class="btn btn-sm btn-primary fw-bold text-nowrap shadow-sm" style="font-size: 0.75rem;" onclick="assignOrder('{o_id}', '{f_cur}', '{f_amt}', '{t_amt}', '{acc_email}', '{acc_group}')">Phân Đơn</button>
                                </div>
                                """

                            header_html = ""
                            if po_idx == 0:
                                header_html = """
                                <div class="d-flex text-secondary fw-bold mb-2 w-100 align-items-end" style="font-size: 0.8rem; min-width: 1150px;">
                                    <div style="width: 140px;"></div>
                                    <div style="width: 180px;">Mã đơn:</div>
                                    <div style="width: 250px;">Trạng thái:</div>
                                    <div style="width: 140px;">Fiat:</div>
                                    <div style="width: 120px;">Token:</div>
                                    <div style="width: 200px;">PTTT:</div>
                                    <div style="width: 150px;">Tạo lúc:</div>
                                    <div class="flex-grow-1"></div>
                                </div>
                                """

                            separator_class = "mt-2 pt-2 border-top border-warning-subtle" if po_idx > 0 else ""

                            html_blocks += f"""
                            <tr style="background-color: #fffdf5;">
                                <td colspan="9" class="py-2 px-3 border-start border-warning shadow-sm" style="border-left-width: 4px !important;">
                                    {header_html}
                                    <div class="d-flex align-items-center w-100 {separator_class}" style="font-size: 0.85rem; min-width: 1150px;">
                                        <div style="width: 140px;">
                                            <span class="badge bg-warning text-dark shadow-sm" style="font-size: 0.85rem; padding: 6px 10px;">⏳ Đơn Pending</span>
                                        </div>
                                        <div style="width: 180px;" class="font-monospace text-dark fs-6">{o_id}</div>
                                        <div style="width: 250px;" class="text-primary fw-bold d-flex align-items-center fs-6">{st_text}{confirm_badge}</div>
                                        <div style="width: 140px;" class="text-danger fw-bold fs-6">{f_amt} <span style="font-size: 0.8rem;">{f_cur}</span></div>
                                        <div style="width: 120px;" class="text-success fw-bold fs-6">{t_amt} <span style="font-size: 0.8rem;">{t_id}</span></div>
                                        <div style="width: 200px;">{p_html}</div>
                                        <div style="width: 150px;" class="text-muted">{o_time}</div>
                                        <div class="flex-grow-1 border-start border-warning ps-3 ms-2">
                                            {assign_html}
                                        </div>
                                    </div>
                                </td>
                            </tr>
                            """

                for po_idx, po in enumerate(cfg_orphaned_orders):
                    tr_start = f'<tr style="background-color: #fffdf5;">{left_td}' if is_first_row else '<tr style="background-color: #fffdf5;">'
                    is_first_row = False
                    
                    st = str(po.get('status', ''))
                    st_text = ORDER_STATUS_MAP.get(st, f'Unknown ({st})')
                    c_date = po.get('createDate', '0')
                    o_time = "N/A"
                    if c_date != '0':
                        try: o_time = (datetime.datetime.utcfromtimestamp(int(c_date)/1000) + datetime.timedelta(hours=7)).strftime('%d/%m/%Y %H:%M:%S')
                        except: pass
                    f_amt = fmt_num(po.get('amount', '0'))
                    f_cur = po.get('currencyId', '')
                    t_amt = fmt_num(po.get('quantity', '0'))
                    t_id = po.get('tokenId', '')
                    o_id = po.get('id', '')
                    ad_id_origin = po.get('itemId', '')
                    acc_email = po.get('account_email', '')
                    acc_group = po.get('account_group', group_name)
                    
                    conf_pay_term = po.get('confTerm') or po.get('confirmedPayTerm') or {}
                    pay_term_list = po.get('termList') or po.get('paymentTermList') or []
                    
                    p_type_numeric = '0'
                    p_name = po.get('paymentMethodName') or po.get('paymentName') or ''

                    if isinstance(conf_pay_term, dict):
                        if conf_pay_term.get('paymentType'):
                            p_type_numeric = str(conf_pay_term.get('paymentType'))
                        if not p_name and conf_pay_term.get('paymentConfigVo'):
                            p_name = conf_pay_term['paymentConfigVo'].get('paymentName', '')
                            
                    if (not p_type_numeric or p_type_numeric == '0') and isinstance(pay_term_list, list) and len(pay_term_list) > 0 and isinstance(pay_term_list[0], dict):
                        p_type_numeric = str(pay_term_list[0].get('paymentType', '0'))
                        if not p_name and pay_term_list[0].get('paymentConfigVo'):
                            p_name = pay_term_list[0]['paymentConfigVo'].get('paymentName', '')
                            
                    if not p_type_numeric or p_type_numeric == '0':
                        p_type_numeric = str(po.get('paymentType', '0'))
                        
                    if not p_name and p_type_numeric != '0':
                        p_name = PAYMENT_METHODS.get(p_type_numeric, p_type_numeric)

                    if not p_name or p_name == '0':
                        p_name = 'N/A'
                        
                    p_html = f'<div class="text-dark fw-bold mb-1" data-ptype="{p_type_numeric}"><span class="badge bg-light text-dark border shadow-sm">{p_name}</span></div>'
                    
                    assign_info = assigned_map.get(o_id, {})
                    current_g = assign_info.get('group', "") if isinstance(assign_info, dict) else assign_info
                    is_conf = assign_info.get('is_confirmed', 0) if isinstance(assign_info, dict) else 0
                    
                    confirm_badge = '<span style="color: #0f5132; font-weight: bold; background-color: #d1e7dd; border: 1px solid #badbcc; padding: 3px 8px; border-radius: 6px; font-size: 11px; margin-left: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.05); display: inline-flex; align-items: center;"><i class="fas fa-check-circle me-1"></i>Đã XN</span>' if is_conf else ''

                    assign_html = ""
                    if side_code == '0':
                        opts = "".join([f'<option value="{g}" {"selected" if g == current_g else ""}>{g.upper()}</option>' for g in all_groups])
                        assign_html = f"""
                        <div class="d-flex align-items-center justify-content-end h-100">
                            <select id="assign-group-{o_id}" class="form-select form-select-sm border-primary shadow-sm me-2 text-primary fw-bold" style="width: 100px; font-size: 0.8rem;">
                                <option value="">- Chọn -</option>
                                {opts}
                            </select>
                            <button class="btn btn-sm btn-primary fw-bold text-nowrap shadow-sm" style="font-size: 0.75rem;" onclick="assignOrder('{o_id}', '{f_cur}', '{f_amt}', '{t_amt}', '{acc_email}', '{acc_group}')">Phân Đơn</button>
                        </div>
                        """

                    header_html = ""
                    if po_idx == 0:
                        header_html = """
                        <div class="d-flex text-secondary fw-bold mb-2 w-100 align-items-end" style="font-size: 0.8rem; min-width: 1150px;">
                            <div style="width: 140px;"></div>
                            <div style="width: 180px;">Mã đơn:</div>
                            <div style="width: 250px;">Trạng thái:</div>
                            <div style="width: 140px;">Fiat:</div>
                            <div style="width: 120px;">Token:</div>
                            <div style="width: 200px;">PTTT:</div>
                            <div style="width: 150px;">Tạo lúc:</div>
                            <div class="flex-grow-1"></div>
                        </div>
                        """

                    separator_class = "mt-2 pt-2 border-top border-warning-subtle" if po_idx > 0 else ""

                    html_blocks += f"""
                    {tr_start}
                        <td colspan="9" class="py-2 px-3 border-start border-warning shadow-sm" style="border-left-width: 4px !important;">
                            {header_html}
                            <div class="d-flex align-items-center w-100 {separator_class}" style="font-size: 0.85rem; min-width: 1150px;">
                                <div style="width: 140px;">
                                    <span class="badge bg-warning text-dark shadow-sm" style="font-size: 0.85rem; padding: 6px 10px;">⏳ Đơn Pending</span>
                                </div>
                                <div style="width: 180px;" class="font-monospace text-dark fs-6">{o_id}</div>
                                <div style="width: 250px;" class="text-primary fw-bold d-flex align-items-center fs-6">{st_text}{confirm_badge}</div>
                                <div style="width: 140px;" class="text-danger fw-bold fs-6">{f_amt} <span style="font-size: 0.8rem;">{f_cur}</span></div>
                                <div style="width: 120px;" class="text-success fw-bold fs-6">{t_amt} <span style="font-size: 0.8rem;">{t_id}</span></div>
                                <div style="width: 200px;">{p_html}</div>
                                <div style="width: 150px;" class="text-muted">{o_time}</div>
                                <div class="flex-grow-1 border-start border-warning ps-3 ms-2">
                                    {assign_html}
                                </div>
                            </div>
                        </td>
                    </tr>
                    """
            html_blocks += '</tbody>'

        unmatched_ads = [ad for ad in formatted_ads if ad['side'] == side_code and ad['id'] not in matched_ad_ids]
        side_unmatched_orders = [o for o in unmatched_orders if str(o.get('side', '')) == side_code]

        if unmatched_ads or side_unmatched_orders:
            html_blocks += '<tbody id="tbody-unmatched">'
            
            rowspan = sum(1 + len(orders_by_ad.get(ad['id'], [])) for ad in unmatched_ads) + len(side_unmatched_orders)
            left_td_unmatched = f'<td rowspan="{rowspan}" class="bg-danger-subtle border-end px-3 py-3 text-center align-middle"><span class="badge bg-danger shadow-sm mb-1">⚠️ Chưa phân loại</span><div class="text-muted" style="font-size: 0.75rem;">Không khớp với cấu hình Market nào.</div></td>'
            
            is_first_row = True
            
            for ad in unmatched_ads:
                type_str = '<span class="badge bg-success shadow-sm px-3 py-1">Mua</span>' if ad['side'] == '0' else '<span class="badge bg-danger shadow-sm px-3 py-1">Bán</span>'
                status_html = '<span class="text-success fw-bold">Online</span>'
                
                remark_safe = ad['remark'].replace("'", "\\'").replace('"', '&quot;').replace('\n', ' ')
                period_val = ad['paymentPeriod']
                pref_str = json.dumps(ad['tradingPreferenceSet']).replace("'", "\\'").replace('"', '&quot;')
                
                btn_detail = f'''<button class="btn btn-sm btn-outline-info py-0 px-2 ms-1" onclick="showAdDetails('{remark_safe}', '{period_val}', '{pref_str}')" title="Xem chi tiết">Chi tiết</button>'''
                btn_del = f'''<button class="btn btn-sm btn-outline-danger py-0 px-2 ms-1" onclick="removeAd(this, '{ad["id"]}', '{ad["email"]}', {ad['side']})" title="Xóa quảng cáo">Xóa</button>'''
                status_html += " " + btn_detail + " " + btn_del
                
                tr_start = f'<tr data-ad-id="{ad["id"]}">{left_td_unmatched}' if is_first_row else f'<tr data-ad-id="{ad["id"]}">'
                is_first_row = False
                
                html_blocks += f"""
                {tr_start}
                    <td class="fw-bold text-dark px-3 align-middle">{ad['email']}</td>
                    <td class="text-secondary align-middle" style="font-size: 0.85rem;">{ad['id']}</td>
                    <td class="align-middle">{type_str}</td>
                    <td class="text-primary fw-bold text-nowrap align-middle">{ad['price']} <span class="text-muted" style="font-size:0.8rem">{ad['fiat']}</span></td>
                    <td class="text-dark text-nowrap align-middle"><span class="fw-bold">{ad['last_qty']}</span> <small class="text-muted">/ {ad['frozen_qty']} {ad['token']}</small></td>
                    <td class="text-muted text-nowrap align-middle" style="font-size: 0.85rem;">{ad['min_amt']} - {ad['max_amt']}</td>
                    <td class="text-danger fw-bold align-middle" style="font-size: 0.85rem; max-width: 250px; white-space: normal;">{ad['pays_str']}</td>
                    <td class="text-dark text-nowrap align-middle" style="font-size: 0.85rem;">{ad['time_str']}</td>
                    <td class="align-middle">{status_html}</td>
                </tr>
                """
                
                if ad['id'] in orders_by_ad:
                    for po_idx, po in enumerate(orders_by_ad[ad['id']]):
                        st = str(po.get('status', ''))
                        st_text = ORDER_STATUS_MAP.get(st, f'Unknown ({st})')
                        c_date = po.get('createDate', '0')
                        o_time = "N/A"
                        if c_date != '0':
                            try: o_time = (datetime.datetime.utcfromtimestamp(int(c_date)/1000) + datetime.timedelta(hours=7)).strftime('%d/%m/%Y %H:%M:%S')
                            except: pass
                        f_amt = fmt_num(po.get('amount', '0'))
                        f_cur = po.get('currencyId', '')
                        t_amt = fmt_num(po.get('quantity', '0'))
                        t_id = po.get('tokenId', '')
                        o_id = po.get('id', '')
                        acc_email = po.get('account_email', ad['email'])
                        acc_group = po.get('account_group', group_name)
                        
                        conf_pay_term = po.get('confTerm') or po.get('confirmedPayTerm') or {}
                        pay_term_list = po.get('termList') or po.get('paymentTermList') or []
                        
                        p_type_numeric = '0'
                        p_name = po.get('paymentMethodName') or po.get('paymentName') or ''

                        if isinstance(conf_pay_term, dict):
                            if conf_pay_term.get('paymentType'):
                                p_type_numeric = str(conf_pay_term.get('paymentType'))
                            if not p_name and conf_pay_term.get('paymentConfigVo'):
                                p_name = conf_pay_term['paymentConfigVo'].get('paymentName', '')
                                
                        if (not p_type_numeric or p_type_numeric == '0') and isinstance(pay_term_list, list) and len(pay_term_list) > 0 and isinstance(pay_term_list[0], dict):
                            p_type_numeric = str(pay_term_list[0].get('paymentType', '0'))
                            if not p_name and pay_term_list[0].get('paymentConfigVo'):
                                p_name = pay_term_list[0]['paymentConfigVo'].get('paymentName', '')
                                
                        if not p_type_numeric or p_type_numeric == '0':
                            p_type_numeric = str(po.get('paymentType', '0'))
                            
                        if not p_name and p_type_numeric != '0':
                            p_name = PAYMENT_METHODS.get(p_type_numeric, p_type_numeric)

                        if not p_name or p_name == '0':
                            p_name = 'N/A'
                            
                        p_html = f'<div class="text-dark fw-bold mb-1" data-ptype="{p_type_numeric}"><span class="badge bg-light text-dark border shadow-sm">{p_name}</span></div>'
                        
                        assign_info = assigned_map.get(o_id, {})
                        current_g = assign_info.get('group', "") if isinstance(assign_info, dict) else assign_info
                        is_conf = assign_info.get('is_confirmed', 0) if isinstance(assign_info, dict) else 0
                        
                        confirm_badge = '<span style="color: #0f5132; font-weight: bold; background-color: #d1e7dd; border: 1px solid #badbcc; padding: 3px 8px; border-radius: 6px; font-size: 11px; margin-left: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.05); display: inline-flex; align-items: center;"><i class="fas fa-check-circle me-1"></i>Đã XN</span>' if is_conf else ''
                        
                        assign_html = ""
                        if side_code == '0':
                            opts = "".join([f'<option value="{g}" {"selected" if g == current_g else ""}>{g.upper()}</option>' for g in all_groups])
                            assign_html = f"""
                            <div class="d-flex align-items-center justify-content-end h-100">
                                <select id="assign-group-{o_id}" class="form-select form-select-sm border-primary shadow-sm me-2 text-primary fw-bold" style="width: 100px; font-size: 0.8rem;">
                                    <option value="">- Chọn -</option>
                                    {opts}
                                </select>
                                <button class="btn btn-sm btn-primary fw-bold text-nowrap shadow-sm" style="font-size: 0.75rem;" onclick="assignOrder('{o_id}', '{f_cur}', '{f_amt}', '{t_amt}', '{acc_email}', '{acc_group}')">Phân Đơn</button>
                            </div>
                            """

                        header_html = ""
                        if po_idx == 0:
                            header_html = """
                            <div class="d-flex text-secondary fw-bold mb-2 w-100 align-items-end" style="font-size: 0.8rem; min-width: 1150px;">
                                <div style="width: 140px;"></div>
                                <div style="width: 180px;">Mã đơn:</div>
                                <div style="width: 250px;">Trạng thái:</div>
                                <div style="width: 140px;">Fiat:</div>
                                <div style="width: 120px;">Token:</div>
                                <div style="width: 200px;">PTTT:</div>
                                <div style="width: 150px;">Tạo lúc:</div>
                                <div class="flex-grow-1"></div>
                            </div>
                            """

                        separator_class = "mt-2 pt-2 border-top border-warning-subtle" if po_idx > 0 else ""

                        html_blocks += f"""
                        <tr style="background-color: #fffdf5;">
                            <td colspan="9" class="py-2 px-3 border-start border-warning shadow-sm" style="border-left-width: 4px !important;">
                                {header_html}
                                <div class="d-flex align-items-center w-100 {separator_class}" style="font-size: 0.85rem; min-width: 1150px;">
                                    <div style="width: 140px;">
                                        <span class="badge bg-warning text-dark shadow-sm" style="font-size: 0.85rem; padding: 6px 10px;">⏳ Đơn Pending</span>
                                    </div>
                                    <div style="width: 180px;" class="font-monospace text-dark fs-6">{o_id}</div>
                                    <div style="width: 250px;" class="text-primary fw-bold d-flex align-items-center fs-6">{st_text}{confirm_badge}</div>
                                    <div style="width: 140px;" class="text-danger fw-bold fs-6">{f_amt} <span style="font-size: 0.8rem;">{f_cur}</span></div>
                                    <div style="width: 120px;" class="text-success fw-bold fs-6">{t_amt} <span style="font-size: 0.8rem;">{t_id}</span></div>
                                    <div style="width: 200px;">{p_html}</div>
                                    <div style="width: 150px;" class="text-muted">{o_time}</div>
                                    <div class="flex-grow-1 border-start border-warning ps-3 ms-2">
                                        {assign_html}
                                    </div>
                                </div>
                            </td>
                        </tr>
                        """
            html_blocks += '</tbody>'
            
        html_blocks += "</table></div>"

    if not formatted_ads and not wp_configs:
        html_blocks = "<div class='text-center py-5 text-muted'>Không có dữ liệu quảng cáo.</div>"
        
    return jsonify({"status": "success", "html": html_blocks})

@main_bp.route('/api/get_exact_sell_price', methods=['POST'])
def get_exact_sell_price():
    data = request.json
    currency = data.get('fiat', '').upper()
    payments_list = data.get('payments', [])
    target_amount = float(data.get('fiat_amt', 0))
    
    try:
        from models import Setting, P2PData
        from sqlalchemy import cast, Float
        setting = Setting.query.first()
        min_execute_rate = setting.min_execute_rate if setting else 0.0
        
        q = P2PData.query.filter_by(currency=currency, side='1')
        if min_execute_rate > 0: 
            q = q.filter(cast(P2PData.recent_execute_rate, Float) >= min_execute_rate)
            
        raw_items = q.order_by(cast(P2PData.price, Float).asc()).all()
        
        valid_prices = []
        for item in raw_items:
            if payments_list:
                ad_payments = [p.strip() for p in str(item.payments).split(',')]
                has_exact_match = False
                for pp in payments_list:
                    if pp.strip() in ad_payments:
                        has_exact_match = True
                        break
                if not has_exact_match:
                    continue
                    
            try:
                price_val = float(str(item.price).replace(',', '').strip())
                min_a = float(str(item.min_amount).replace(',', '').strip())
                max_a = float(str(item.max_amount).replace(',', '').strip())
                
                if target_amount > 0:
                    if target_amount < min_a or target_amount > max_a:
                        continue
                        
                valid_prices.append(price_val)
            except:
                continue 
                
        if not valid_prices:
            return jsonify({"status": "error", "message": "Không tìm thấy giá Bán nào phù hợp với số tiền này trên thị trường."})
            
        if len(valid_prices) > 1:
            diff = valid_prices[1] - valid_prices[0]
            if diff / valid_prices[0] > 0.05:
                best_price = valid_prices[1]
            else:
                best_price = valid_prices[0]
        else:
            best_price = valid_prices[0]
            
        currency_scale = 2 if '.' in str(best_price) else 0
        step = 10**-currency_scale if currency_scale > 0 else 1
        suggested_price = best_price - step
        
        return jsonify({
            "status": "success", 
            "price": f"{suggested_price:.{currency_scale}f}" if currency_scale > 0 else str(int(suggested_price))
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)})