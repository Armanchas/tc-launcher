import copy

import pytest

from tclauncher.gamedownload import ManifestError, ManifestUnreachable, fetch_manifest, parse_manifest

URL = "https://dl.example/game/manifest.json"
GOOD = {"format": 1, "build": "b1", "base": "b1/", "files": [
    {"path": "Prospect/Binaries/Win64/The Cycle Setup.exe", "size": 3, "xxh128": "a" * 32, "zsize": 2}]}


def with_file(**changes):
    data = copy.deepcopy(GOOD)
    data["files"][0].update(changes)
    return data


def test_object_url_encodes_spaces():
    m = parse_manifest(GOOD, URL)
    assert m.object_url(m.files[0]) == \
        "https://dl.example/game/b1/Prospect/Binaries/Win64/The%20Cycle%20Setup.exe.zst"


@pytest.mark.parametrize("path", ["/etc/x", "../x", "a/../../x", "C:/x", "a\\b", "", "a//b", "./x",
                                  # Windows: a stream, trailing dot/space, device names
                                  "a/b:c", "a./b", "a /b", "a/b.", "NUL", "a/con.txt", "Lpt1"])
def test_unsafe_paths_refused(path):
    with pytest.raises(ManifestError):
        parse_manifest(with_file(path=path), URL)


def test_unknown_format_refused():
    data = copy.deepcopy(GOOD)
    data["format"] = 2
    with pytest.raises(ManifestError):
        parse_manifest(data, URL)


def test_duplicate_paths_refused_case_insensitively():
    data = copy.deepcopy(GOOD)
    other = dict(data["files"][0], path=data["files"][0]["path"].upper())
    data["files"].append(other)
    with pytest.raises(ManifestError):
        parse_manifest(data, URL)


@pytest.mark.parametrize("changes", [
    {"size": "3"}, {"size": -1}, {"zsize": None}, {"zsize": True},
    {"xxh128": "z" * 32}, {"xxh128": "A" * 32}, {"xxh128": "a" * 31},
])
def test_bad_types_refused(changes):
    with pytest.raises(ManifestError):
        parse_manifest(with_file(**changes), URL)


def test_missing_zsize_refused():
    data = copy.deepcopy(GOOD)
    del data["files"][0]["zsize"]
    with pytest.raises(ManifestError):
        parse_manifest(data, URL)


@pytest.mark.parametrize("data", [None, [], "x", {"format": 1}, {**GOOD, "files": []}])
def test_non_manifest_shapes_refused(data):
    with pytest.raises(ManifestError):
        parse_manifest(data, URL)


def test_fetch_ok(http_server):
    import json
    http_server.files["/game/manifest.json"] = json.dumps(GOOD).encode()
    m = fetch_manifest(http_server.url + "/game/manifest.json")
    assert m.build == "b1"
    from tclauncher.backend import USER_AGENT
    assert http_server.requests[0][1]["User-Agent"] == USER_AGENT


def test_fetch_html_200_is_manifest_error(http_server):
    http_server.files["/m.json"] = b"<html>hi</html>"
    with pytest.raises(ManifestError):
        fetch_manifest(http_server.url + "/m.json")


def test_fetch_empty_200_is_manifest_error(http_server):
    http_server.files["/m.json"] = b""
    with pytest.raises(ManifestError):
        fetch_manifest(http_server.url + "/m.json")


def test_fetch_404_and_unreachable_are_manifest_errors(http_server):
    with pytest.raises(ManifestError):
        fetch_manifest(http_server.url + "/nope.json")
    with pytest.raises(ManifestError):
        fetch_manifest("http://127.0.0.1:1/m.json")


def test_totals():
    data = copy.deepcopy(GOOD)
    data["files"].append({"path": "b.bin", "size": 10, "xxh128": "b" * 32, "zsize": 4})
    m = parse_manifest(data, URL)
    assert m.total_size == 13
    assert m.total_zsize == 6


@pytest.mark.parametrize("status", [408, 429, 500, 503])
def test_a_server_hiccup_is_unreachable(http_server, status):
    http_server.statuses["/m.json"] = [status]
    with pytest.raises(ManifestUnreachable):
        fetch_manifest(http_server.url + "/m.json")


def test_unreachable_is_told_apart_from_a_bad_list(http_server):
    with pytest.raises(ManifestUnreachable):
        fetch_manifest("http://127.0.0.1:1/m.json")
    http_server.files["/m.json"] = b"<html>hi</html>"
    for url in (http_server.url + "/nope.json", http_server.url + "/m.json", "not a url"):
        with pytest.raises(ManifestError) as e:
            fetch_manifest(url)
        assert not isinstance(e.value, ManifestUnreachable)
