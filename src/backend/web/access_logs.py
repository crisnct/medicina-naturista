"""Keep personal data out of the access log: no client address and no owner query string.

The client address is still used in memory for the rate limits; it is never written to the log,
as the privacy policy says.
"""

import logging
import re

_OWNER_QUERY = re.compile(r"(/owner)\?[^ ]*")


class AccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            # Uvicorn's access record: (client address, method, path, HTTP version, status).
            record.args = ("-",) + tuple(
                _OWNER_QUERY.sub(r"\1?[redacted]", value) if isinstance(value, str) else value
                for value in record.args[1:]
            )
        record.msg = _OWNER_QUERY.sub(r"\1?[redacted]", str(record.msg))
        return True
