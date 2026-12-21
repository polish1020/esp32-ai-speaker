"""XiaoGPT login adapter, upstream yihong0618/xiaogpt (MIT, see XIAOGPT-LICENSE)."""

from contextlib import asynccontextmanager
import miservice
from miservice.miaccount import UA_OTP, ACCOUNT_BASE
from yarl import URL

PASS_TOKEN_KEYS = ("deviceId", "userId", "passToken")


class MiAccount(miservice.MiAccount):
    """Log in again with the last passToken before falling back to the password.

    MiService drops the whole token when a request is rejected, so its relogin
    would start from a new deviceId and may ask for a verification code again.
    """

    pass_token: dict | None = None

    def request(self, url, method="GET", **kwargs):
        request = super().request(url, method, **kwargs)
        if (
            method == "GET"
            and (kwargs.get("headers") or {}).get("User-Agent") == UA_OTP
        ):
            return self._follow_phone_confirmation(request, kwargs)
        return request

    @asynccontextmanager
    async def _follow_phone_confirmation(self, request, kwargs):
        # Backport Yonsm/MiService#64 until a release includes the OTP redirect.
        async with request as response:
            yield response
            page = response.url
            if (
                str(page.origin()) != ACCOUNT_BASE
                or page.path != "/fe/service/verifyPhone"
                or not (confirm_url := page.query.get("confirmUrl"))
            ):
                return

        target = page.join(URL(confirm_url))
        if str(target.origin()) != ACCOUNT_BASE:
            raise ValueError("Unexpected Xiaomi phone confirmation URL")
        async with super().request(str(target), **kwargs) as confirmation:
            confirmation.raise_for_status()
            await confirmation.read()

    async def mi_request(self, sid, url, data, headers, relogin=True):
        await self._load_token()
        return await super().mi_request(sid, url, data, headers, relogin)

    async def login(self, sid):
        await self._load_token()
        if not self.token and self.pass_token:
            self.token = dict(self.pass_token)
        return await super().login(sid)

    async def _load_token(self):
        if self.token is None and self.token_store:
            self.token = await self.token_store.load_token()
        if self.token and all(k in self.token for k in PASS_TOKEN_KEYS):
            self.pass_token = {k: self.token[k] for k in PASS_TOKEN_KEYS}


class BoundAccount(MiAccount):
    """No unattended password login, token deletion or interactive OTP on failure."""

    async def login(self, sid):
        return False
