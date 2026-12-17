"""PANOPTO_HOST: set by hand, or learned from the first lecture link pasted into the app."""
import env
import login

LINK = "https://school.cloud.panopto.eu/Panopto/Pages/Viewer.aspx?id=13ded4e4-dc2c-4781-825d-b4ab006a7b3d"


def test_the_host_is_learned_from_the_first_link(tmp_path, monkeypatch):
    monkeypatch.setattr(env, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("PANOPTO_HOST", raising=False)
    assert env.viewer_url("abc") == ""
    env.remember_panopto_host("https://www.youtube.com/watch?v=x")
    assert env.panopto_host() == ""
    env.remember_panopto_host(LINK)
    assert env.panopto_host() == "school.cloud.panopto.eu"
    assert "PANOPTO_HOST=school.cloud.panopto.eu" in (tmp_path / ".env").read_text()
    env.remember_panopto_host("https://other.hosted.panopto.com/Panopto/Pages/Viewer.aspx?id=1")
    assert env.panopto_host() == "school.cloud.panopto.eu"          # the first one stays
    assert env.viewer_url("abc") == "https://school.cloud.panopto.eu/Panopto/Pages/Viewer.aspx?id=abc"


def test_a_pasted_address_is_trimmed_to_the_host(monkeypatch):
    monkeypatch.setenv("PANOPTO_HOST", "https://school.cloud.panopto.eu/Panopto/")
    assert env.panopto_host() == "school.cloud.panopto.eu"


def test_login_opens_where_it_can(monkeypatch):
    monkeypatch.delenv("PANOPTO_HOST", raising=False)
    assert login.login_page("") == ""
    assert login.login_page("", LINK) == "https://school.cloud.panopto.eu/Panopto/Pages/Sessions/List.aspx"
    monkeypatch.setenv("PANOPTO_HOST", "uni.hosted.panopto.com")
    assert login.login_page("") == "https://uni.hosted.panopto.com/Panopto/Pages/Sessions/List.aspx"
    assert login.login_page("https://x/y") == "https://x/y"
