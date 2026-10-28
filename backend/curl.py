"""تحلیل cURL ارسالی کاربر: متد، آدرس، هدرها، بدنه و وجود Authorization را برای مدل جدا می‌کند."""

from __future__ import annotations

import re
import shlex
from typing import List, Optional


_CURL_START_RE = re.compile(r"\bcurl(?:\.exe)?\s+(?:-{1,2}[a-zA-Z]|['\"]?https?://)", re.I)
_CURL_ARG_OPTS = {
    "-X", "--request", "-H", "--header", "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii",
    "-u", "--user", "--url", "-A", "--user-agent", "-b", "--cookie", "-F", "--form", "-e", "--referer", "-o", "--output",
    "-T", "--upload-file", "-m", "--max-time", "--connect-timeout", "-x", "--proxy", "--cacert", "-E", "--cert", "--key",
}
_CURL_DATA_OPTS = {"-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--data-ascii"}
_CURL_ATTACHED = ("-X", "-H", "-d", "-u", "-A", "-b", "-F", "-e", "-o", "-T", "-m", "-x", "-E")  # مثل -XPOST یا -HAccept:x
_AUTH_HEADER_RE = re.compile(r"^(authorization|proxy-authorization|x-api-key|api-key|apikey|x-auth-token)\s*:", re.I)


def _analyze_curl_regex(text: str) -> str:
    """نسخهٔ سادهٔ پشتیبان (وقتی shlex نتواند متن را بخواند؛ مثلاً کوتیشن ناقص)."""
    method = re.search(r"(?:-X|--request)\s+(GET|POST|PUT|DELETE|PATCH)", text, re.I)
    url = re.search(r"(?:curl[^'\"]*)?['\"]?(https?://[^\s'\"]+)['\"]?", text)
    headers = re.findall(r"(?:-H|--header)\s+['\"]([^'\"]+)['\"]", text, re.I)
    data = re.search(r"(?:-d|--data(?:-raw|-binary)?)\s+['\"]([\s\S]*?)['\"]", text, re.I)
    has_auth = bool(re.search(r"authorization|bearer|api.?key", text, re.I))
    method_name = method.group(1).upper() if method else ("POST" if data else "GET")
    return (
        "### تحلیل cURL ارسالی کاربر:\n"
        f"- Method: {method_name}\n"
        f"- URL: {url.group(1) if url else ''}\n"
        f"- Headers: {', '.join(headers) or 'ندارد'}\n"
        f"- Body: {data.group(1) if data else 'ندارد'}\n"
        f"- دارای Authorization: {'بله' if has_auth else 'خیر'}"
    )


def analyze_curl(text: str) -> Optional[str]:
    """اگر پیام cURL باشد، متد/آدرس/هدرها/بدنه را جدا می‌کند و متن تحلیل را برای مدل برمی‌گرداند.

    با shlex خوانده می‌شود: cURL چندخطی (\\ و ^)، کوتیشن تک/جفت، JSON با کوتیشن داخلی، -u، --url، -G، -I، -XPOST و --request=POST.
    """
    m = _CURL_START_RE.search(text)
    if not m:
        return None
    command = re.sub(r"[\\^]\s*\r?\n", " ", text[m.start():])
    try:
        tokens = shlex.split(command)
    except ValueError:
        return _analyze_curl_regex(text)
    method = url = user = None
    headers: List[str] = []
    data: List[str] = []
    forms: List[str] = []
    get_flag = head_flag = False
    i = 1  # tokens[0] همان curl است
    pending_url: Optional[str] = None
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        opt, value = tok, None
        if tok.startswith("--") and "=" in tok:
            opt, value = tok.split("=", 1)
        elif tok.startswith("-") and not tok.startswith("--") and len(tok) > 2 and tok[:2] in _CURL_ATTACHED:
            opt, value = tok[:2], tok[2:]
        if opt in _CURL_ARG_OPTS:
            if value is None:
                if i >= len(tokens):
                    break
                value, i = tokens[i], i + 1
            if opt in ("-X", "--request"):
                method = value.upper()
            elif opt in ("-H", "--header"):
                headers.append(value)
            elif opt in _CURL_DATA_OPTS:
                data.append(value)
            elif opt in ("-F", "--form"):
                forms.append(value)
            elif opt in ("-u", "--user"):
                user = value.split(":", 1)[0]
            elif opt == "--url":
                url = url or value
            continue
        if opt in ("-G", "--get"):
            get_flag = True
        elif opt in ("-I", "--head"):
            head_flag = True
        elif opt.startswith("-") and len(opt) > 1:
            continue  # پرچم‌هایی مثل -s -k -L -v --compressed -sSL
        elif pending_url is None:
            if re.match(r"https?://", opt, re.I):
                url = url or opt
            elif re.search(r"^[\w.-]+\.[a-z]{2,}(?::\d+)?(?:/|$)|^localhost(?::\d+)?(?:/|$)", opt, re.I):
                pending_url = opt  # آدرس بدون http://
    url = url or pending_url or ""
    body = "&".join(data) if data else ("; ".join(forms) if forms else "")
    method_name = method or ("HEAD" if head_flag else "GET" if get_flag else "POST" if (data or forms) else "GET")
    auth_header = any(_AUTH_HEADER_RE.match(h.strip()) for h in headers)
    has_auth = bool(user) or auth_header or bool(re.search(r"authorization|bearer|api.?key", text, re.I))
    auth_note = "بله" + (" (Basic با -u)" if user and not auth_header else "") if has_auth else "خیر"
    if len(body) > 2000:
        body = body[:2000] + "…"
    return (
        "### تحلیل cURL ارسالی کاربر:\n"
        f"- Method: {method_name}\n"
        f"- URL: {url}\n"
        f"- Headers: {', '.join(headers) or 'ندارد'}\n"
        f"- Body: {body or 'ندارد'}\n"
        f"- دارای Authorization: {auth_note}"
    )
