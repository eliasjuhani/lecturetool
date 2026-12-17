"""login.py --auto: it must only call the login done once Panopto really hands the lecture over."""
import login

LECTURE = "https://school.cloud.panopto.eu/Panopto/Pages/Viewer.aspx?id=13ded4e4-dc2c-4781-825d-b4ab006a7b3d"


class Reply:
    def __init__(self, data):
        self.data = data

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class Ctx:
    def __init__(self, data):
        self.data, self.asked = data, []
        self.request = self

    def get(self, url, **kw):
        self.asked.append((url, kw.get("params", {})))
        return Reply(self.data)


def test_panopto_is_asked_the_way_yt_dlp_asks():
    ctx = Ctx({"Delivery": {"SessionName": "Luento"}})
    assert login.can_watch(ctx, LECTURE) is True
    url, params = ctx.asked[0]
    assert url == "https://school.cloud.panopto.eu/Panopto/Pages/Viewer/DeliveryInfo.aspx"
    assert params["deliveryId"] == "13ded4e4-dc2c-4781-825d-b4ab006a7b3d" and params["responseType"] == "json"


def test_a_login_page_or_an_error_code_is_not_logged_in():
    assert login.can_watch(Ctx({"ErrorCode": 2, "ErrorMessage": "login"}), LECTURE) is False
    assert login.can_watch(Ctx(ValueError("html, not json")), LECTURE) is None
    assert login.can_watch(Ctx({"Delivery": {}}), "https://example.org/not-a-lecture") is None


class Page:
    url = LECTURE

    def __init__(self, ctx):
        self.ctx = ctx

    def goto(self, url, **kw):
        self.ctx.went = url

    def wait_for_timeout(self, ms):
        self.ctx.waits += 1
        if self.ctx.waits == 2:                     # the person finishes logging in
            self.ctx.data = {"Delivery": {}}


class Browser(Ctx):
    def __init__(self, data):
        super().__init__(data)
        self.waits, self.closed = 0, False
        self.pages = [Page(self)]

    def cookies(self):
        return [{"domain": ".school.cloud.panopto.eu", "name": ".ASPXAUTH", "value": "x"}]

    def close(self):
        self.closed = True


class PW:
    def __init__(self, ctx):
        self.firefox = self
        self.ctx = ctx

    def launch_persistent_context(self, **kw):
        assert kw["headless"] is False             # the window opens at once, no slow hidden try first
        return self.ctx


class Args:
    browser, profile, url, check = "firefox", ".browser", login.login_page("", LECTURE), LECTURE


def test_the_window_waits_for_the_lecture_and_then_closes_itself():
    ctx = Browser({"ErrorCode": 2})
    cookies = login.auto(PW(ctx), Args())
    assert cookies and ctx.closed and ctx.went == LECTURE and ctx.waits == 2


def test_a_session_that_still_works_closes_the_window_at_once():
    ctx = Browser({"Delivery": {}})
    assert login.auto(PW(ctx), Args()) and ctx.waits == 0
