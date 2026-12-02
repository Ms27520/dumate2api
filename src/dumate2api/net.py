"""HTTP opener 选择：本机请求必须绕过系统代理，云端请求优先走代理。

本机 DuMate 后端在 127.0.0.1，`HTTP(S)_PROXY` 存在时 urllib 会把请求交给
代理，直连的本地服务因此 401/超时；反过来企业租户域在部分内网只能经系统
代理访问，Windows 原生没设代理变量时又只能直连。两种场景分开使用。
"""

import urllib.error
import urllib.request

_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def direct():
    """绕过 HTTP(S)_PROXY 的 opener（本机后端固定用这个）。"""
    return _DIRECT


def system():
    """遵循 HTTP(S)_PROXY 的默认 opener（云端调用默认用这个）。"""
    return urllib.request.build_opener()


def open_with_fallback(request, timeout, prefer_proxy=True):
    """先按偏好尝试代理/直连，连接层失败再换另一种；HTTP 错误原样抛出。

    只用于幂等的 GET（取 token / 用户信息）。POST 不重试，避免重复提交任务。
    """
    openers = (system(), direct()) if prefer_proxy else (direct(), system())
    last_error = None
    for opener in openers:
        try:
            return opener.open(request, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except Exception as exc:  # URLError / timeout / 代理拒绝
            last_error = exc
    raise last_error