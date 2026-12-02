"""新版移动交通大学的 CAS / OAuth 登录；二次验证由用户提供验证码。"""
import base64
import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlparse
import time

import requests
import globalLogger

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA


AUTHORIZE_URL = (
    'https://org.xjtu.edu.cn/openplatform/oauth/authorize'
    '?responseType=code&scope=user_info&appId=1659&state=1234'
    '&redirectUri=http%3A%2F%2F202.117.17.144%3A8080%2Fweb%2Fcas%2Foauth2url.html'
)
CAS = 'https://login.xjtu.edu.cn/cas'
VENUE_URL = 'http://202.117.17.144:8080/web/product/show.html'


class LoginDeadline:
    """早间登录的单调时钟预算；放号前后缩短网络等待和重试间隔。"""

    def __init__(self, expires_at, release_at, clock=time.monotonic):
        self.expires_at = expires_at
        self.release_at = release_at
        self.clock = clock

    def _phase(self, now):
        if now < self.release_at - 10:
            return 5, 2, self.release_at - 10
        if now < self.release_at:
            return 1, 0.5, self.release_at
        if now < self.release_at + 10:
            return 1, 0.5, self.release_at + 10
        return 5, 2, self.expires_at

    def request_timeout(self):
        now = self.clock()
        timeout, _, boundary = self._phase(now)
        return min(timeout, boundary - now, self.expires_at - now)

    def retry_interval(self, default, attempt_started):
        now = self.clock()
        if attempt_started < self.release_at <= now:
            return 0
        _, interval, boundary = self._phase(now)
        return min(default, interval, boundary - now)


class LoginError(RuntimeError):
    pass


class MFARequired(LoginError):
    pass


class VenueNotReady(LoginError):
    def __init__(self, response, reason='venue_session_pending'):
        super().__init__('场馆尚未返回有效登录页面。')
        self.response = response
        self.reason = reason


class VenueRestricted(LoginError):
    def __init__(self, response):
        super().__init__('场馆页面明确提示预约受限，请在 App 中核对账号状态。')
        self.response = response
        self.reason = 'venue_restricted'


class LoginForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.fields = {}
        self.userno = ''

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.active = attrs.get('id') == 'fm1'
        if tag == 'input':
            if attrs.get('id') == 'userno':
                self.userno = attrs.get('value', '')
            if self.active and attrs.get('name') and attrs.get('type') not in ('checkbox', 'submit'):
                self.fields[attrs['name']] = attrs.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form':
            self.active = False


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def venue_identity(response, initial_probe=False):
    identity = LoginForm()
    identity.feed(response.text)
    path = urlparse(response.url).path if isinstance(response.url, str) else ''
    if path.endswith('/errorpage.html'):
        visible = VisibleText()
        visible.feed(response.text)
        text = ''.join(visible.parts)
        if any(marker in text for marker in ('禁止预约', '限制预约', '黑名单', '账号冻结', '账户冻结', '无预约权限')):
            raise VenueRestricted(response)
        if not initial_probe:
            raise VenueNotReady(response, 'venue_error_page')
        return ''
    return identity.userno


def error_details(error):
    """只记录异常类型、HTTP 状态、方法和无查询参数的地址。"""
    detail = {'error_type': type(error).__name__}
    response = getattr(error, 'response', None)
    request = getattr(error, 'request', None)
    if response is not None:
        detail['http_status'] = response.status_code
        request = response.request
    if isinstance(error, (VenueNotReady, VenueRestricted)):
        detail['reason'] = error.reason
    if request is not None:
        parsed = urlparse(request.url)
        detail['endpoint'] = parsed.scheme + '://' + parsed.netloc + parsed.path
        detail['method'] = request.method
    return detail


def _request(session, method, url, deadline=None, **kwargs):
    timeout = (deadline.request_timeout() if isinstance(deadline, LoginDeadline)
               else min(15, deadline - time.monotonic()) if deadline is not None else 15)
    if timeout <= 0:
        raise requests.Timeout('Login time budget exhausted')
    started = time.monotonic()
    try:
        response = getattr(session, method.lower())(url, timeout=timeout, **kwargs)
        # 跳转可能含票据，日志从不记录查询参数、Cookie、请求体和响应体。
        parsed = urlparse(response.url if isinstance(response.url, str) else url)
        globalLogger.logger.info('登录请求 %s %s%s HTTP=%s 耗时=%.3fs',
                                 method, parsed.netloc, parsed.path, response.status_code,
                                 time.monotonic() - started)
        response.raise_for_status()
        return response
    except requests.RequestException as error:
        globalLogger.logger.warning('登录请求失败 timeout=%.3fs 耗时=%.3fs 详情 %s',
                                    timeout, time.monotonic() - started, error_details(error))
        raise


def _get(session, url, deadline=None, **kwargs):
    response = _request(session, 'GET', url, deadline, **kwargs)
    response.encoding = 'utf-8'
    return response


def _post_json(session, url, deadline=None, **kwargs):
    response = _request(session, 'POST', url, deadline, **kwargs)
    result = response.json()
    if result.get('code') != 0:
        raise LoginError('身份验证请求未通过，请在 App 中确认账号状态；未重复尝试。')
    return result.get('data') or {}


def login(session, username, password, venue_id, mfa_method=None, code_reader=None, deadline=None):
    # 已有有效场馆会话时，直接确认身份，避免每次都重新经过 CAS。
    venue = _get(session, VENUE_URL, deadline, params={'id': str(venue_id)})
    identity = venue_identity(venue, initial_probe=True)
    if identity:
        return identity
    page = _get(session, AUTHORIZE_URL, deadline)
    if urlparse(page.url).hostname == 'login.xjtu.edu.cn':
        form = LoginForm()
        form.feed(page.text)
        if not form.fields.get('execution'):
            raise LoginError('新版登录页面未返回登录表单。')
        key = _get(session, CAS + '/jwt/publicKey', deadline).text
        cipher = PKCS1_v1_5.new(RSA.import_key(key))
        encrypted = '__RSA__' + base64.b64encode(cipher.encrypt(password.encode('utf-8'))).decode('ascii')
        fields = form.fields
        fields.update(username=username, password=encrypted)
        mfa = _post_json(session, CAS + '/mfa/detect', deadline, data={
            'loginType': 'passwordLogin', 'username': username,
            'password': encrypted, 'fpVisitorId': '',
        })
        fields['mfaState'] = mfa.get('state', '')
        if mfa.get('need'):
            if mfa_method not in ('sms', 'email') or code_reader is None:
                raise MFARequired('学校要求二次验证；用 --login --mfa sms 或 --mfa email 获取验证码并登录。')
            kind = 'securephone' if mfa_method == 'sms' else 'secureemail'
            guard = _get(session, CAS + '/mfa/initByType/' + kind,
                         params={'state': mfa['state']}).json()
            if guard.get('code') != 0:
                raise LoginError('无法初始化二次验证。')
            guard = guard.get('data') or {}
            server = guard.get('attestServerUrl', '').rstrip('/')
            parsed = urlparse(server)
            if parsed.scheme != 'https' or not (parsed.hostname or '').endswith('.xjtu.edu.cn'):
                raise LoginError('二次验证地址不是学校 HTTPS 地址，已停止。')
            gid = guard.get('gid')
            if not gid:
                raise LoginError('二次验证未返回有效会话。')
            _post_json(session, server + '/api/guard/' + kind + '/send', json={'gid': gid})
            # 联系方式不输出，验证码不存入配置或日志。
            code = code_reader('验证码已发送，请输入短信验证码：' if mfa_method == 'sms' else '验证码已发送，请输入邮箱验证码：')
            verified = _post_json(session, server + '/api/guard/' + kind + '/valid',
                                  json={'gid': gid, 'code': code.strip()})
            if verified.get('status') != 2:
                raise LoginError('验证码未通过验证，请重新登录。')
        # 交互验证码的等待不占用后台登录重试预算。
        submitted = _request(session, 'POST', page.url, None if mfa_method else deadline, data=fields)
        if isinstance(submitted.url, str) and urlparse(submitted.url).hostname == 'login.xjtu.edu.cn':
            raise LoginError('统一身份认证未完成，请在 App 中检查密码、验证码或账号状态。')
    venue = _get(session, VENUE_URL, None if mfa_method else deadline, params={'id': str(venue_id)})
    identity = venue_identity(venue)
    if not identity:
        raise VenueNotReady(venue)
    return identity


def retryable_error(error, retry_not_ready=False):
    response = getattr(error, 'response', None)
    status = response.status_code if response is not None else None
    return (isinstance(error, (requests.Timeout, requests.ConnectionError))
            or isinstance(error, VenueNotReady) and retry_not_ready
            or isinstance(error, requests.HTTPError) and
            (status in (408, 429) or status == 404 and retry_not_ready
             or status is not None and 500 <= status < 600))


def retry_delay(error, default):
    response = getattr(error, 'response', None)
    if response is None or response.status_code != 429:
        return default
    retry_after = response.headers.get('Retry-After')
    if not retry_after:
        return default
    try:
        seconds = float(retry_after)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(retry_after) - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        except (TypeError, ValueError):
            seconds = 0
    return max(default, seconds)


def login_with_retry(session, username, password, venue_id, mfa_method=None, code_reader=None,
                     report=None, max_attempts=6, max_seconds=90,
                     retry_interval=None, retry_not_ready=False,
                     release_in_seconds=None,
                     sleeper=time.sleep, clock=time.monotonic):
    report = report if report is not None else {}
    started = clock()
    deadline = started + max_seconds
    timing = (LoginDeadline(deadline, started + release_in_seconds, clock)
              if release_in_seconds is not None and mfa_method is None else None)
    for attempt in range(1, max_attempts + 1):
        attempt_started = clock()
        report.update(attempts=attempt, status='logging_in')
        try:
            identity = login(session, username, password, venue_id, mfa_method, code_reader,
                             deadline=timing if timing is not None else deadline)
            report.update(status='authenticated', elapsed_seconds=round(clock() - started, 3))
            report.pop('error', None)
            globalLogger.logger.info('登录成功：第 %s 次尝试，总耗时 %.3fs', attempt, clock() - started)
            return identity
        except Exception as error:
            retryable = retryable_error(error, retry_not_ready)
            # 交互验证失败后不自动重新发送短信或邮箱验证码。
            retryable = retryable and mfa_method is None
            report.update(status='mfa_required' if isinstance(error, MFARequired) else 'login_failed',
                          error=error_details(error), elapsed_seconds=round(clock() - started, 3))
            delay = retry_interval if retry_interval is not None else min(2 ** attempt, 8)
            if timing is not None:
                delay = timing.retry_interval(delay, attempt_started)
            # 服务端限流等待优先，不能为了对齐放号时间而截短 Retry-After。
            delay = retry_delay(error, delay)
            if (not retryable or attempt == max_attempts
                    or clock() + delay >= deadline):
                globalLogger.logger.error('登录停止：第 %s 次尝试，详情 %s', attempt, report['error'])
                raise
            globalLogger.logger.warning('登录暂时失败：第 %s/%s 次，%.1fs 后重试，详情 %s',
                                        attempt, max_attempts, delay, report['error'])
            sleeper(delay)
