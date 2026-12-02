"""Windows 当前用户加密的登录会话，仅供本地定时任务复用。"""
import ctypes
from ctypes import wintypes
import json
import hashlib
from pathlib import Path

from requests.cookies import create_cookie
import globalLogger

def session_path():
    name = ctypes.create_unicode_buffer(256)
    length = wintypes.DWORD(len(name))
    if not ctypes.WinDLL('advapi32', use_last_error=True).GetUserNameW(name, ctypes.byref(length)):
        raise ctypes.WinError(ctypes.get_last_error())
    account = hashlib.sha256(name.value.encode('utf-8')).hexdigest()[:12]
    return Path(__file__).parent / '.local' / ('session-' + account + '.bin')


SESSION_FILE = session_path()


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(data, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        function = crypt.CryptUnprotectData
        function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        result = function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        function = crypt.CryptProtectData
        function.argtypes = [ctypes.POINTER(Blob), wintypes.LPCWSTR, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        result = function(ctypes.byref(source), 'BadmintonXJTU session', None, None, None, 1, ctypes.byref(target))
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


def save_session(session, username, path=SESSION_FILE):
    fields = ('version', 'name', 'value', 'port', 'domain', 'path', 'secure',
              'expires', 'discard', 'comment', 'comment_url', 'rfc2109')
    cookies = []
    for cookie in session.cookies:
        entry = {key: getattr(cookie, key) for key in fields}
        entry['rest'] = cookie._rest
        cookies.append(entry)
    data = {'username': username, 'user_agent': session.headers.get('User-Agent'), 'cookies': cookies}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(_crypt(json.dumps(data).encode('utf-8')))
    temporary.replace(path)


def load_session(session, username, path=SESSION_FILE):
    path = Path(path)
    if not path.exists():
        return False
    try:
        data = json.loads(_crypt(path.read_bytes(), decrypt=True))
        if data.get('username') != username:
            return False
        cookies = [create_cookie(**cookie) for cookie in data['cookies']]
    except (OSError, ValueError, KeyError, TypeError) as error:
        # 保留原文件便于排查，转入正常登录；不输出加密数据或会话内容。
        globalLogger.logger.warning('会话缓存无法读取，将重新登录：%s', type(error).__name__)
        return False
    for cookie in cookies:
        session.cookies.set_cookie(cookie)
    session.cookies.clear_expired_cookies()
    if data.get('user_agent'):
        session.headers['User-Agent'] = data['user_agent']
    return True
