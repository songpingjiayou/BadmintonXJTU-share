#!/usr/bin/env python3
#coding:utf-8
import base64
import datetime
from email.mime.text import MIMEText
import json
import re
import smtplib
import time
import traceback
import requests
import pytz as pytz
from yzm.slider_yzm import build_post
from SpiderAgency import ua_change
import globalLogger
from pathlib import Path
from campus_login import login_with_retry as campus_login
from campus_login import venue_identity
from session_store import load_session, save_session
tz = pytz.timezone('Asia/Shanghai') 

def userInfoRead():
    with open(Path(__file__).parent / 'docs/user_config.json','r', encoding='utf-8-sig') as f:
      return json.load(f)


class TimeoutSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs.setdefault('timeout', 15)
        return super().request(method, url, **kwargs)

def email(text:str,info:dict):
    '''使用stmp邮箱服务发送邮件
    text:要发送的字符信息
    info[0]:email from whom, eg. ****@****.com
    info[1]:email to whom, eg. ****@****.com
    info[2]:smtp Sever地址,eg:smtp.qq.com
    info[3]:开放的端口号
    info[4]:授权密码而非账户密码
    '''
    msg = MIMEText(text, 'plain', 'utf-8')
    msg_From = info["from"]
    msg_To = info["to"]
    smtpSever = info["smtpServer"]
    smtpPort = info["port"]
    sqm = info["AuthorizationCode"]

    msg['from'] = msg_From
    msg['to'] = msg_To
    msg['subject'] = 'Python自动邮件-羽毛球场预约%s' % time.ctime()
    smtp = smtplib
    smtp = smtplib.SMTP_SSL(smtpSever)

    #smtplib的connect（连接到邮件服务器）、login（登陆验证）、sendmail（发送邮件）
    smtp.connect(smtpSever, smtpPort)
    smtp.login(msg_From, sqm)
    smtp.sendmail(msg_From, msg_To, str(msg))
    smtp.quit()

class YiDongJiaoDa(object):
    def __init__(self,username,passward,PlatFlag:str,date='',venue_name='') -> None:
        '''
        username:登录平台用户名；passward：登录平台密码
        PlatFlag: 场馆编号，103 为创新港二号巨构羽毛球场
        date：要预定的日期，格式为2022-06-11
        '''
        self.username = username
        self.passward = passward
        self.session = TimeoutSession()
        # self.session.keep_alive = False
        self.session.headers['User-Agent'] = ua_change()
        globalLogger.logger.info("Random select UA header:%s",self.session.headers['User-Agent'])
        # print('随机配置UA信息',self.session.headers['User-Agent'])
        #41 一楼 42 三楼
        self.platid = str(PlatFlag)
        self.venue_name = venue_name or {'41': '兴庆一楼', '42': '兴庆三楼', '103': '创新港二号巨构羽毛球场'}.get(self.platid, self.platid)
        self.available_dates = []
        self.allplat = {}
        self.slot_snapshot = {}
        self.authenticated = False
        
        # if date == '':
        #     today = datetime.datetime.today()
        #     five_days_after = today + datetime.timedelta(days=4)
        #     self.date = five_days_after.strftime("%Y-%m-%d")
        # else:
        self.date = date
        load_session(self.session, self.username)

    def login(self, mfa_method=None, code_reader=None, **retry_options):
        self.authenticated = False
        self.login_report = {}
        try:
            self.userId = campus_login(self.session, self.username, self.passward,
                                       self.platid, mfa_method, code_reader, report=self.login_report,
                                       **retry_options)
            self.authenticated = True
            save_session(self.session, self.username)
            return 'authenticated'
        except Exception as exc:
            return exc

    def login_again(self):
        if not self.authenticated:
            raise RuntimeError('Login required before booking.')
        return 'authenticated'

    def search(self, mode):
        """查询场馆页面实际开放的日期和可用场地，不提交订单。"""
        base = 'http://202.117.17.144:8080/web'
        page = self.session.get(base + '/product/show.html', params={'id': self.platid})
        page.raise_for_status()
        page.encoding = 'utf-8'
        venue_identity(page)  # HTTP 200 错误页也必须识别，交给早间刷新逻辑处理。
        self.available_dates = sorted(set(re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"', page.text)))
        if not self.available_dates:
            raise RuntimeError('场馆页面没有返回可预约日期，请检查场馆编号或接口。')
        if mode == 0:
            dates = self.available_dates
        elif mode == 1:
            dates = [self.available_dates[-1]]
        elif mode == 2:
            if self.date not in self.available_dates:
                raise ValueError(f'日期 {self.date} 不在可预约范围：{self.available_dates}')
            dates = [self.date]
        else:
            raise ValueError('mode 必须为 0、1 或 2')
        return self._query_dates(dates)

    def search_date(self, date):
        """直接查询指定日期库存，只发一次请求，不读取日期页面。"""
        date = datetime.date.fromisoformat(date).isoformat()
        return self._query_dates([date])

    def prepare_booking_candidates(self, date, time_no=None):
        """一次读取场次编号，可限定时段；不按空闲状态筛选，不读取价格。"""
        date = datetime.date.fromisoformat(date).isoformat()
        response = self.session.get('http://202.117.17.144:8080/web/product/findOkArea.html',
                                    params={'s_date': date, 'serviceid': self.platid},
                                    timeout=3, allow_redirects=False)
        response.raise_for_status()
        rows = response.json().get('object')
        if not isinstance(rows, list):
            raise RuntimeError('接口没有提供场次编号，无法直接预约。')
        courts = []
        seen = {}
        for row in rows:
            stock = row.get('stock') or {}
            slot_time = stock.get('time_no')
            if time_no is not None and slot_time != time_no:
                continue
            if not isinstance(slot_time, str) or '-' not in slot_time:
                raise RuntimeError('场次时段信息不完整，已停止。')
            if str(stock.get('serviceid')) != self.platid or stock.get('s_date') != date:
                raise RuntimeError('场次编号的场馆或日期不符，已停止。')
            # 仅尝试正常场次；管理预留或不可选状态不作为候选。
            if str(row.get('status')) not in ('1', '2'):
                continue
            identifiers = (str(row.get('id')), str(row.get('stockid')))
            if not all(value.isdecimal() and int(value) > 0 for value in identifiers) or not row.get('sname'):
                raise RuntimeError('场次编号不完整，已停止。')
            slot_key = (slot_time, row['sname'])
            if slot_key in seen:
                if seen[slot_key] != identifiers:
                    raise RuntimeError('同一场次返回冲突编号，已停止。')
                continue
            seen[slot_key] = identifiers
            courts.append((identifiers[0], row['sname'], str(row['status']), slot_time, identifiers[1]))
        return courts

    def _query_dates(self, dates):
        base = 'http://202.117.17.144:8080/web'
        self.allplat = {}
        self.slot_snapshot = {}
        for date in dates:
            response = self.session.get(base + '/product/findOkArea.html',
                                        params={'s_date': date, 'serviceid': self.platid},
                                        allow_redirects=False)
            response.raise_for_status()
            payload = response.json()
            rows = payload.get('object')
            if not isinstance(rows, list):
                raise RuntimeError('接口未返回场地列表，请检查登录状态或接口。')
            courts = []
            received_at = time.monotonic()
            for row in rows:
                stock = row.get('stock') or {}
                if str(stock.get('serviceid')) != self.platid:
                    raise RuntimeError('接口返回其他场馆的数据，已停止处理。')
                if stock.get('s_date') is not None and stock['s_date'] != date:
                    raise RuntimeError('接口返回其他日期的数据，已停止处理。')
                if str(row.get('status')) == '1':
                    self.slot_snapshot[(date, str(row['id']))] = {
                        'venue_id': self.platid, 'status': '1', 'price': stock.get('price'),
                        'received_at': received_at,
                    }
                    courts.append((str(row['id']), row['sname'], '1',
                                   stock['time_no'], str(row['stockid'])))
            self.allplat[date] = courts
            globalLogger.logger.info('%s %s: %s available slots', self.venue_name, date, len(courts))
        return self.allplat

    def select(self, priority: list, mode) -> list:
        """按时段优先级从实际可用场地中选择。"""
        for date, courts in self.allplat.items():
            for hour in priority:
                for court in courts:
                    if court[3].split(':', 1)[0].zfill(2) == str(hour).zfill(2):
                        return list(court) + [date]
        return []

    def book(self,isEmail:bool, selectplat, InfoList:list = [],thread_id=''):
        '''
        isEmail 是否发送邮件
        selectplat 选择的场地
        InfoList 为邮箱配置的端口密码等
        '''
        self.last_booking_response = None
        if not selectplat:
            globalLogger.logger.info("No courts meet the requirement.")
            return 0,'null','null'
        #--------------------------------------------------
        # self.login_again()
        for i in range(0,10):

            attempt_started = time.monotonic()

            # get figure
            url_yzm ="http://202.117.17.144:8080/gen"
            r = self.session.get(url_yzm)
            r.raise_for_status()
            response_json = r.json()
            captcha_received = time.monotonic()
            globalLogger.logger.info('Booking timing: captcha_fetch=%.3fs attempt=%s',
                                     captcha_received - attempt_started, i + 1)
            start_idx = len("data:image/jpeg;base64,")
            backgroundImage = response_json["captcha"]["backgroundImage"][start_idx:]
            bgImg = base64.b64decode(backgroundImage)
            with open("yzm/img/bgImg.png",'wb') as f:
                f.write(bgImg)
            start_idx = len("data:image/png;base64,")
            sliderImage = response_json["captcha"]["sliderImage"][start_idx:]
            sldImg = base64.b64decode(sliderImage)
            with open("yzm/img/sliderImg.png",'wb') as f:
                f.write(sldImg)
            
            bg_shape = [response_json["captcha"]["backgroundImageWidth"] , response_json["captcha"]["backgroundImageHeight"]]
            slider_shape = [response_json["captcha"]["sliderImageWidth"] , response_json["captcha"]["sliderImageHeight"]]
            if bg_shape[1] != slider_shape[1]:
                slider_shape[1] = bg_shape[1]
            show_shape = (260,159)
            k = show_shape[1]/bg_shape[1]
            # show_shape = bg_shape
            # k = 1
            _yzm = build_post(show_shape,(round(slider_shape[0]*k),show_shape[1]),k)
            captcha_prepared = time.monotonic()
            globalLogger.logger.info('Booking timing: captcha_prepare=%.3fs', captcha_prepared - captcha_received)
            id = response_json["id"]
            yzm = json.dumps(_yzm) + f"synjones{id}synjoneshttp://202.117.17.144:8071"
            url_tobook = 'http://202.117.17.144:8080/web/order/tobook.html'
            data = {
                "param": json.dumps({
                    "stockdetail": {
                        selectplat[4]: selectplat[0]
                    }, 
                    "venueReason":"","fileUrl":"","remark":"",
                    "address":self.platid}),
                "yzm":yzm,
                "json":'true'
            }
            submit_started = time.monotonic()
            r = self.session.post(url_tobook,data=data,allow_redirects=False)
            globalLogger.logger.info('Booking timing: submit_response=%.3fs HTTP=%s attempt_total=%.3fs',
                                     time.monotonic() - submit_started, r.status_code,
                                     time.monotonic() - attempt_started)
            r.raise_for_status()
            payload = r.json()
            if not isinstance(payload, dict):
                self.last_booking_response = {'result': 'invalid_shape', 'message': '预约接口未返回 JSON 对象'}
                raise RuntimeError('预约接口响应格式异常，请先核对订单。')
            msg = payload.get('message') or ''
            safe_message = msg if isinstance(msg, str) else '非文本业务提示'
            for secret in (self.username, self.passward):
                if secret:
                    safe_message = safe_message.replace(secret, '[redacted]')
            result_code = payload.get('result')
            self.last_booking_response = {
                'result': str(result_code)[:64] if isinstance(result_code, (str, int, float, bool)) else None,
                'message': safe_message[:500],
            }
            globalLogger.logger.info('Booking server result: %s', self.last_booking_response)
            obj = payload.get('object') or {}
            orderId = obj.get('orderid') or (obj.get('order') or {}).get('orderid')
            if msg == '验证码有误！':
                globalLogger.logger.info("Retry slider auth code recognition.")
                continue
                
            elif msg == "USERNOTLOGINYET":
                raise RuntimeError('场馆登录已过期，已停止预约，请重新验证登录。')
            elif "已过有效期" in msg:
                globalLogger.logger.error("Auth code is out of validity.")
                pass
            elif orderId:
                globalLogger.logger.info("Successful for reservation.")
                if isEmail and InfoList:
                    platName = '  ' + self.venue_name + '  '
                    email_inf = '您的羽毛球场预约小助手已为您预约成功了\n场地信息:\n'+ \
                        selectplat[-1] + platName +selectplat[1] + '  ' + selectplat[3]
                    email(email_inf,InfoList[0])
                    globalLogger.logger.info("Successful for sending the email.")
                
                return 1,orderId,selectplat[3][:2]     #True success
            else:
                if str(payload.get('result')) != '0':
                    raise RuntimeError('预约响应未明确确认是否创建订单，请先在 App 中核对。')
                globalLogger.logger.info('场馆明确拒绝本次预约：%s', safe_message[:500])
                return 0,'null','null'
        return 0,'null','null'

        # orderid = re.findall(r'"orderid":"([\d]*?)"',r.text)[0]
        # print("orderid",orderid)
        # return orderid

    def buy(self,orderid,querypwd):
        '''
        orderid 为预定后返回的订单号  querypwd为一卡通查询密码
        '''
        print("正在购买，请稍后…………")
        url_showpay ='http://202.117.17.144:8080/web/pay/paymentPlatform/showpay.html'
        param = {
            'orderid': orderid,
            'payid': '6'
        }
        r =self.session.get(url_showpay,params=param)
        # print("url_payplat",r.status_code)

        # tranamt account sno toaccount thirdsystem thirdorderid ordertype sign orderdesc praram1 thirdurl
        param_for_next = re.findall(r'name="(.*?)".*?value="(.*?)"',r.text)
        data={}
        for p in param_for_next:
            data[p[0]] = p[1]
        url_creatorder ='http://202.117.1.244:9001/Order/CreateOrder'
        r = self.session.post(url_creatorder,data=data)
        print("第三方支付系统已唤起",r.status_code)
        #得到信息中有orderid_2
        pattern = r'\w[0-9]{28}'
        orderid_2 = re.search(pattern,r.text,re.S).group()
        # print("orderid_2",orderid_2)

        url_CommonMobilePay ='http://202.117.1.244:9001/Pay/CommonMobilePay'
        data={
            'orderid': orderid_2,
            'payid': '1',
            'param1':'000',
            'paytype':'phonep'
        }
        r = self.session.post(url_CommonMobilePay,data=data, allow_redirects=False)
        print('Pay',r.status_code)
        if r.status_code==200:
            print("支付成功")
            return True
        else:
            return False
    

def bmt_for_thread(ydjd:YiDongJiaoDa, userInfo,mode,thread_id,isEmail):
    '''为线程创建的调用接口。
    mode：0表示检漏模式；1表示定时抢场地模式
    '''
    if mode == 1:
        method = userInfo.get('mfa_method')
        ticket = ydjd.login(method, input if method else None)
        if not isinstance(ticket, str) or not ydjd.authenticated:
            globalLogger.logger.error("登录失败，未启动预约：%s", ticket)
            return
        now_time = datetime.datetime.fromtimestamp(int(time.time()), tz)
        globalLogger.logger.info(f"登录后的时间：{now_time}")
        hour, minute, second = map(int, userInfo.get('release_time', '08:40:00').split(':'))
        target_time = now_time.replace(hour=hour, minute=minute, second=second, microsecond=0)
        globalLogger.logger.info(f"目标时间：{target_time}")
        seconds = max(0, (target_time - now_time).total_seconds())
        globalLogger.logger.info(f"休眠时间：{seconds}s")
        time.sleep(seconds)
        circulation_num = 5
        plat_booked_num = 0
        while (circulation_num>0 and plat_booked_num < int(userInfo.get("max_bookings", 2)) ):
            try:
                ydjd.search(mode)
                selectplat = ydjd.select(userInfo['priority'],mode)
                globalLogger.logger.info("选择的场地是："+str(selectplat))
                if selectplat:
                    ydjd.login_again()
                    status,id,sTime = ydjd.book(isEmail,selectplat,userInfo['emailConfig'],thread_id)
                    if status == 1:
                        plat_booked_num += 1
                        userInfo['priority'][:] = [h for h in userInfo['priority'] if str(h).zfill(2) != sTime]
                        ydjd.buy(id,userInfo['searchPwd'])
            except Exception as e:
                globalLogger.logger.error(e)
                globalLogger.logger.error("\n" + traceback.format_exc())
            time.sleep(1)
            circulation_num -= 1
        return
    else:        
        #由于定时任务是相互独立的，在抢到一定数量的场地之后应当及时关停程序，否则会无休止地执行下去
        try:
            ydjd.search(mode)
            selectplat = ydjd.select(userInfo['priority'],mode)
            globalLogger.logger.info("选择的场地是：" + str(selectplat))
            if selectplat:
                status,id,_a = ydjd.book(isEmail,selectplat,userInfo['emailConfig'])
                if status == 1:
                    confirm = input("Input OK to buy: ")
                    if confirm == "OK":
                        ydjd.buy(id,userInfo['searchPwd'])
                        exit(0)
                        return True
        except Exception as e:
            globalLogger.logger.error(e)
            globalLogger.logger.error("\n" + traceback.format_exc())

        #     print(e)
        return False

def query_main():
    import argparse
    parser = argparse.ArgumentParser(description='只查询场地，不下单、不支付、不发邮件')
    parser.add_argument('--query', action='store_true', help='查询模式（默认）')
    parser.add_argument('--login', action='store_true', help='额外验证配置中的登录凭据')
    parser.add_argument('--mfa', choices=['sms', 'email'], help='学校二次验证方式')
    parser.add_argument('--date', help='指定查询日期，YYYY-MM-DD')
    args = parser.parse_args()
    if args.mfa and not args.login:
        parser.error('--mfa 需要同时使用 --login')
    globalLogger._init()
    cfg = userInfoRead()
    client = YiDongJiaoDa(cfg['username'], cfg['pwd'], cfg.get('venue_id', cfg['floor']),
                         args.date or cfg.get('date', ''), cfg.get('venue_name', ''))
    if args.login:
        ticket = client.login(args.mfa, input if args.mfa else None)
        if not isinstance(ticket, str) or not client.authenticated:
            raise RuntimeError(f'登录失败：{ticket}；未执行预约。')
        print('登录验证成功')
    client.search(2 if client.date else 0)
    print('场馆:', client.venue_name, '编号:', client.platid)
    print('可预约日期:', ', '.join(client.available_dates))
    for date, courts in client.allplat.items():
        print(date, '可用场次:', len(courts))
        for court in courts:
            print(' ', court[1], court[3])
    print('按当前时段偏好选择:', client.select(cfg['priority'], 0) or '暂无匹配场地')
    print('只读查询完成，未提交预约或支付。')


if __name__ == '__main__':
    query_main()
