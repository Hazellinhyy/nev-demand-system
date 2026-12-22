"""只重试传输中断或临时网关故障，主动限制和身份错误不重试。"""

import re


def transient(error, status=None):
    text = str(error).lower()
    if status in (401, 403, 429) or re.search(
        r"\b(401|403|429)\b|验证|受限|登录|过于频繁|限制访问|重定向", text
    ):
        return False
    return status in (408, 500, 502, 503, 504) or bool(
        re.search(
            r"timeout|timed out|net::err_(connection|network|timed|empty|http2|failed)|connection reset|server disconnected|超时|http (408|500|502|503|504)",
            text,
        )
    )
