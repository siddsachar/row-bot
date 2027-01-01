"""An app's settings as a backup holds them: every way a key is written down, and settings that only look like one."""
from __future__ import annotations

import json
import re
import time

import pytest

from row_bot.mcp_client import auth
from row_bot.mcp_client.archived_settings import PLACEHOLDER, asked_again, without_keys

pytestmark = pytest.mark.subsystem

LONG = "MadeUpZq7pLx92KeyRr41Tn"
SHORT = "MadeUpx9"
SITE = "https://example.com"
GUID = "3f2b8c1e-77aa-4d10-9c55-0b1e2f3a4c5d"
COMMIT = "cb80a5e046c12a95490debc8b4bfa4da8f89f363"


def _args(*values: str) -> dict:
    return {"args": list(values)}


def _url(value: str) -> dict:
    return {"url": value}


# What is saved, and what a backup keeps of it.
CLEANED = {
    # JSON as one argument.
    "JSON": (_args("--config", '{"apiKey":"' + SHORT + '","region":"eu"}'), '{"apiKey":"your-key","region":"eu"}'),
    "JSON laid out by hand": (_args('{ "port" : 1e3,\t"token" :"' + SHORT + '" , "place": "K\\u00f6ln" }'),
                              '{ "port" : 1e3,\t"token" :"your-key" , "place": "K\\u00f6ln" }'),
    "JSON with escaped quotes": (_args("run", "x", "--config", '{\\"apiKey\\":\\"' + SHORT + '\\"}'), '{\\"apiKey\\":\\"your-key\\"}'),
    "JSON of headers": (_args("--headers", '{"Authorization":"Bearer ' + SHORT + '"}'), "--headers"),
    "a header of its own": (_args("--header", f"X-Auth-User: {SHORT}"), "X-Auth-User: your-key"),
    "JSON after an equals sign": (_args('--config={"token": "' + SHORT + '"}'), '--config={"token": "your-key"}'),
    "JSON in quotes": (_args("--config", "'{\"token\": \"" + SHORT + "\"}'"), "'{\"token\": \"your-key\"}'"),
    "JSON with a number": (_args('{"password": 4815162342108}'), '{"password": "your-key"}'),
    "JSON in JSON": (_args(json.dumps({"options": json.dumps({"apiKey": SHORT})})),
                     json.dumps({"options": json.dumps({"apiKey": PLACEHOLDER})})),
    "a list in JSON": (_args('{"keys": ["' + SHORT + '"]}'), '{"keys": ["your-key"]}'),
    "nearly JSON": (_args("{apiKey: '" + SHORT + "'}"), PLACEHOLDER),
    "JSON cut short": (_args('{"apiKey": "' + SHORT), PLACEHOLDER),
    "JSON in a command line": ({"command": "npx thing --config '{\"apiKey\": \"" + SHORT + "\"}' --port 80"},
                               "npx thing --config '{\"apiKey\": \"your-key\"}' --port 80"),
    # A database's line.
    "Password=": (_args("Server=db;Database=shop;User Id=jo;Password=" + SHORT + "!;"), "Server=db;Database=shop;User Id=jo;Password=your-key;"),
    "Password= with a space": (_args("Server=db;Password = my " + SHORT + ";Encrypt=true"), "Server=db;Password = your-key;Encrypt=true"),
    "Password= in quotes": (_args('Server=db;Password="a;' + SHORT + '";Encrypt=true'), "Server=db;Password=your-key;Encrypt=true"),
    "Password= with a quote in it": (_args("Server=db;Password=it's" + SHORT + ";Encrypt=true"), "Server=db;Password=your-key;Encrypt=true"),
    "Pwd=": (_args("Server=db;Uid=jo;Pwd=" + SHORT), "Server=db;Uid=jo;Pwd=your-key"),
    "AccountKey=": (_args("DefaultEndpointsProtocol=https;AccountName=acme;AccountKey=" + LONG + "AzFuA==;"),
                    "DefaultEndpointsProtocol=https;AccountName=acme;AccountKey=your-key;"),
    "words with a password": (_args("host=db user=jo password=" + SHORT + " dbname=shop"), "host=db user=jo password=your-key dbname=shop"),
    "jdbc": (_args("jdbc:sqlserver://db:1433;user=jo;password=" + SHORT + ";"), "jdbc:sqlserver://db:1433;user=jo;password=your-key;"),
    # A database's address.
    "a password": (_args(f"postgres://jo:{SHORT}@db/shop"), "postgres://jo:your-key@db/shop"),
    "a password with a slash": (_args(f"postgres://jo:MadeUp/{SHORT}@db.example.com/shop"), "postgres://jo:your-key@db.example.com/shop"),
    "a password with a hash": (_args(f"postgres://jo:Made#{SHORT}@db.example.com/shop"), "postgres://jo:your-key@db.example.com/shop"),
    "a password with an at": (_args(f"postgres://jo:Made@{SHORT}@db.example.com/shop"), "postgres://jo:your-key@db.example.com/shop"),
    "Go's way to write it": (_args("--dsn", f"jo:{SHORT}@tcp(db:3306)/shop"), "jo:your-key@tcp(db:3306)/shop"),
    "a password with a space": (_args(f"postgres://jo:Made {SHORT}@db/shop"), "postgres://jo:your-key@db/shop"),
    "a password with digits and a slash": (_args(f"postgres://jo:12/{SHORT}@db/shop"), "postgres://jo:your-key@db/shop"),
    "a password in a query": (_args(f"postgres://db:5432/shop?user=jo@example.com&password={SHORT}"),
                              "postgres://db:5432/shop?user=jo@example.com&password=your-key"),
    "an address after a name": (_args("-e", f"DATABASE_URL=postgres://jo:{SHORT}/x@db/shop"), "DATABASE_URL=postgres://jo:your-key@db/shop"),
    "an address in a line": ({"command": f"npx thing postgres://jo:{SHORT}&x@db/shop"}, "npx thing postgres://jo:your-key@db/shop"),
    # A link.
    "a link written its own way": (_url(f"HTTPS://Example.com//a/?api_key={SHORT}&q=%7e&&r=#"), "HTTPS://Example.com//a/?api_key=your-key&q=%7e&&r=#"),
    "%-codes in a query": (_url(f"{SITE}/mcp?code={LONG}AzFuA%3D%3D"), f"{SITE}/mcp?code=your-key"),
    "signs in a query": (_url(f"{SITE}/mcp?code=MadeUp/Zq7pLx92+KeyRr41TnAzFu"), f"{SITE}/mcp?code=your-key"),
    "coded signs in a query": (_url(f"{SITE}/mcp?code=MadeUp%2FZq7pLx92%2BKeyRr41TnAzFu"), f"{SITE}/mcp?code=your-key"),
    "a coded name": (_url(f"{SITE}/mcp?api%5Fkey={SHORT}"), f"{SITE}/mcp?api%5Fkey=your-key"),
    "%-codes in the path": (_url(f"{SITE}/s/{LONG}Mz%3D%3D/mcp"), f"{SITE}/s/your-key/mcp"),
    "signs at the end of a path": (_url(f"{SITE}/s/{LONG}MzQ1Yg==/mcp"), f"{SITE}/s/your-key/mcp"),
    "a bot's path": (_url(f"{SITE}/bot4815162342:AA-{LONG}/mcp"), f"{SITE}/your-key/mcp"),
    "a GUID after no place": (_url(f"{SITE}/s/{GUID}/mcp"), f"{SITE}/s/your-key/mcp"),
    "a GUID after another word": (_url(f"{SITE}/teams/{GUID}/mcp"), f"{SITE}/teams/your-key/mcp"),
    "a commit after no word": (_url(f"{SITE}/s/{COMMIT}/mcp"), f"{SITE}/s/your-key/mcp"),
    "a GUID named a key": (_url(f"{SITE}/mcp?key={GUID}"), f"{SITE}/mcp?key=your-key"),
    # A user with a password, and Windows' way to write an option.
    "-u": (_args("-u", f"jo:{SHORT}"), "jo:your-key"),
    "--user": (_args("--user", f"jo:{SHORT}"), "jo:your-key"),
    "--user=": (_args(f"--user=jo:{SHORT}"), "--user=jo:your-key"),
    "/apikey:": (_args(f"/apikey:{SHORT}"), "/apikey:your-key"),
    "--basic-auth": (_args("--basic-auth", f"jo:{SHORT}"), PLACEHOLDER),
    "--creds": (_args("--creds", SHORT), PLACEHOLDER),
    "--pw": (_args("--pw", SHORT), PLACEHOLDER),
    "--jwt": (_args("--jwt", SHORT), PLACEHOLDER),
    "--bearer": (_args("--bearer", SHORT), PLACEHOLDER),
    "a key like a flag": (_args("--token", "--" + SHORT), PLACEHOLDER),
    # A command in one line.
    "curl -H": (_args("-c", f"curl -H 'Authorization: Bearer {SHORT}' {SITE}"), f"curl -H 'Authorization: Bearer your-key' {SITE}"),
    "curl -H without a space": (_args("-c", f"curl -H'Authorization: Bearer {SHORT}' {SITE}"), PLACEHOLDER),
    "curl -u": (_args("-c", f"curl -u jo:{SHORT} {SITE}"), f"curl -u jo:your-key {SITE}"),
    "PowerShell": (_args("-Command", f"$env:API_KEY='{SHORT}'; npx thing"), "$env:API_KEY='your-key'; npx thing"),
    "PowerShell with spaces": (_args("-Command", f"$env:API_KEY = '{SHORT}'; npx thing"), "$env:API_KEY = 'your-key'; npx thing"),
    "spaces around the sign": (_args(f"token = {SHORT}"), "token = your-key"),
    "cmd": (_args("/c", f"set API_KEY={SHORT}&& npx thing"), "set API_KEY=your-key&& npx thing"),
    "export": (_args("-c", f"export A_TOKEN={SHORT}; npx thing"), "export A_TOKEN=your-key; npx thing"),
    "a quoted key with a space": (_args("-c", f"npx thing --token '{SHORT} abc' --port 80"), "npx thing --token 'your-key' --port 80"),
    "a header without quotes": (_args("-c", f"curl --header Authorization: Bearer {SHORT}"), "curl --header Authorization: Bearer your-key"),
    "a quote left open": (_args("-c", f"npx thing --token 'it''s {SHORT} \" x"), PLACEHOLDER),
    # Copies of the arguments, and other fields.
    "where it came from": ({"source": {"kind": "link", "url": f"{SITE}/mcp?key={SHORT}"}}, f"{SITE}/mcp?key=your-key"),
    "a pasted list of tools": ({"tools": {"include": ["get_token"], "apiKey": SHORT, "headers": {"X-Team": SHORT}}}, "get_token"),
    "a declared value": ({"inputs": [{"key": "notes_address", "default": f"{SITE}/?key={SHORT}"}]}, f"{SITE}/?key=your-key"),
    "requirements": ({"requirements": [{"args": ["--api-key", SHORT]}]}, "--api-key"),
}

KEPT = {
    "a workspace's site": _url("https://acme-corp-workspace.example.com/mcp"),
    "a server's ID in its site": _url(f"https://{GUID}.eu.example.com:6333/mcp"),
    "names in a path": _url(f"{SITE}/w/acme-corp-workspace/teams/acme_corp_2026/v1/projects/12345678/mcp"),
    "names in a query": _url(f"{SITE}/mcp?workspace=acme-corp&region=eu-west-1&project_ref=abcdefghijklmnopqrst"),
    "places in a query": _url(f"{SITE}/mcp?redirect=/Docs/Team2026/Planning&tenant={GUID}"),
    "an organization's GUID": _url(f"{SITE}/orgs/{GUID}/workspaces/{GUID}/mcp"),
    "plain headers": _args("--header", "X-Region: eu-west-1", "--header", "Accept: application/json, text/*", "--header", "X-Auth-User: {user}"),
    "a commit": _args("--commit", COMMIT, f"--commit-id={COMMIT}", f"{SITE}/acme/notes/commits/{COMMIT}"),
    "short numbers": _args("--max-output-tokens", "16000", "--num-tokens", "512", "--pass", "2", "--sort-key=1234567", f"{SITE}/?page_token=3",
                           '{"token":1234567}'),
    "ways to sign in": _args("--auth", "none", "--auth=oauth", "--auth", "basic"),
    "a file's address": _args("--db", "sqlite:///D:/Data/sales.db", "sqlite:////data/sales.db?mode=ro", "file:///D:/Data/"),
    "a link's own spelling": _url("HTTP://Example.com?#"),
    "a tenant's GUID": _args("--tenant", GUID, f"--project-id={GUID}", f"npx thing --org {GUID} --port 80"),
    "a scoped package's link": _url("https://registry.example.com:8080/@acme/notes"),
    "a limit in tokens": _args("--max-tokens", "4096", "--max-tokens=4096", "-e", "MAX_TOKENS=128k", "--token-limit", "4000"),
    "a limit in JSON": _args('{"max_tokens":4096,"keyboard":"us"}'),
    "a folder with a space": _args("-y", "@modelcontextprotocol/server-filesystem@2025.12.18", "D:\\Data\\My files"),
    "packages": _args("-y", "@acme/mcp-server-for-acme-2@1.2.3", "ghcr.io/acme/mcp-server:sha-1a2b3c4d5e6f",
                      "git+https://github.com/acme/mcp-tools-for-work@v1.2.0", "git+ssh://git@github.com/acme/notes.git"),
    "a script's place": _args("D:/Work/Client notes 2026/server.py", "--port", "8123"),
    "folders named like a key": _args("--directory", "C:/Users/jo/Documents/project-key", "run", "server.py"),
    "a key's file": _args("--key-file", "C:/keys/service.pem", "--private-key", "C:\\keys\\service.pem", "--secret", "/run/secrets/notes",
                          "--key", "~/.ssh/id_ed25519"),
    "a subscription's and a client's GUID": _args("--subscription", GUID, "--client-id", GUID),
    "words like a key": _args("--keyboard", "us", "--mode", "key", "--author", "Jo", "--passthrough"),
    "a model": _args("--model", "claude-opus-5-6", "--timezone", "Europe/Berlin", "--app", "ABC123DEF456"),
    "a user's number": _args("run", "--user", "1000:1000", "-u", "0:0"),
    "a volume": _args("-v", "C:\\Data:/data", "-v", "/home/jo/notes:/notes:ro", "-p", "8080:80"),
    "a command": {"command": 'npx -y thing --name "My notes" --port 80 && echo done; exit 0'},
    "words in quotes": {"description": "Jo's notes, and what's \"new\". It asks for Jo's own access token."},
    "a page about it": {"source": {"url": "https://docs.example.com/advanced-ai/accessing-n8n-mcp-server/?include_archived_team_projects="}},
    "an ordinary line": _args("Mode=fast;Region=eu;Level=2"),
    "ordinary JSON": _args('{"region":"eu", "folders":["/data"],"deep":{"on":true}}'),
    "names of values kept elsewhere": _args("--api-key", "${NOTES_KEY}", "--header", "Authorization: Bearer {token}",
                                            "--token=${env:NOTES_TOKEN}", '{"apiKey":"${input:notes}"}', "--password", "%NOTES_PASS%"),
    "what Row-Bot saved": {"inputs": [{"key": "notes_token", "name": "NOTES_TOKEN", "secret": True, "default": ""}], "auth": {"mode": "api_key", "binding": "9f3c1be27a4d4e0c8b6f2a7d51e0c3aa" * 2}, 
                           "tools": {"enabled": {"get_token": True}, "catalog": {"get_token": LONG}},
                           "managed_launch": {"id": GUID, "digest": "sha256:9f3c1be27a4d4e0c8b6f2a7d51e0c3aa", "args": ["--port", "80"]},
                           "bundle": {"sha256": "sha256:9f3c1be27a4d4e0c8b6f2a7d51e0c3aa", "url": f"{SITE}/notes.mcpb"}},
}


@pytest.mark.parametrize("name", CLEANED)
def test_a_key_is_left_out_and_the_rest_stays(name):
    server, says = CLEANED[name]
    before = json.dumps(server)
    kept, touched = without_keys(server)
    texts = [text for value in kept.values() for text in _texts(value)]
    assert touched and "MadeUp" not in json.dumps(kept) and "4815162342108" not in json.dumps(kept)
    assert says in texts
    for was, now in zip([text for value in server.values() for text in _texts(value)], texts, strict=True):  # Letter by letter, but for what was replaced.
        assert not now or re.fullmatch(".+".join(re.escape(part) for part in re.split('"?your-key"?|""', now)), was, re.DOTALL)
    assert json.dumps(server) == before  # The settings in use are never the ones changed.


@pytest.mark.parametrize("name", KEPT)
def test_a_setting_that_is_no_key_stays_as_it_is(name):
    assert without_keys(KEPT[name]) == (KEPT[name], False)


@pytest.mark.parametrize("value", ["$ECRET2026", "%SUMMER2026%", "{hunter22}", "${hunter22}", "${api_key}", "Bearer {" + LONG + "}",
                                   "{sk-" + LONG + "}", "${input:" + LONG + "}", "{api_key}{" + LONG + "}", "{site}:swordfish", "{site}-4815",
                                   "postgres://{site}:swordfish@db/{site}", "Basic {site} correct horse", "{site}-prod", "fast", 4815, ["a"]])
def test_a_header_or_variable_keeps_nothing_but_places_for_what_the_app_asks_for(value):
    inputs = [{"key": "api_key"}, {"key": "site"}]
    for field in ("headers", "env"):
        server = {field: {"Notes": value, "Other": "Bearer {api_key}", "Folder": "{bundle}"}, "inputs": inputs}
        assert without_keys(server) == ({field: {**server[field], "Notes": ""}, "inputs": inputs}, True)
        # Its recipe's very own text is public, whatever it looks like.
        if isinstance(value, str):
            assert without_keys(server, lambda recipe={field: {"Notes": value}}: recipe) == (server, False)
            assert without_keys(server, lambda recipe={field: {"Other": value}}: recipe)[0][field]["Notes"] == ""


@pytest.mark.parametrize("value", [["API_KEY=" + LONG], [{"name": "A", "value": LONG}], "Authorization: " + LONG, 4815162342108])
def test_headers_or_variables_in_a_shape_of_their_own_go_whole(value):
    for field in ("headers", "env"):
        assert without_keys({"command": "npx", field: value}) == ({"command": "npx", field: {}}, True)
    assert without_keys({"command": "npx", "env": None}) == ({"command": "npx", "env": None}, False)


def test_what_its_recipe_says_letter_by_letter_stays():
    """A long ID in a public address, or an image by its digest, can look like a key."""
    link, image = f"https://notes.example.test/api/apps/{LONG}/mcp", f"ghcr.io/notes/mcp@sha256:{LONG * 2}"
    public = {"url": link, "command": "docker", "args": ["run", "--key", image], "source": {"url": link}}
    server = {**public, "managed_launch": {"id": "a1", "args": ["--key", image]}}
    assert without_keys(server, lambda: public) == (server, False)
    assert LONG not in json.dumps(without_keys(server)[0])
    typed = {**server, "args": [*server["args"], "--token", SHORT]}
    kept, touched = without_keys(typed, lambda: public)
    assert touched and SHORT not in json.dumps(kept) and kept["url"] == link and "managed_launch" not in kept


def test_an_emptied_value_is_asked_for_again_unless_something_else_fills_it_in():
    typed = {"command": "synthetic", "env": {"NOTES_KEY": SHORT, "TEAM": "7", "EMPTY": "", "PATH": "/opt"}}
    asked = asked_again("Notes", without_keys(typed)[0], typed)
    assert asked["env"] == {"EMPTY": "", "PATH": ""}  # Empty before, and one no key may set.
    assert [item["name"] for item in asked["auth"]["bindings"]] == ["NOTES_KEY", "TEAM"] and auth.validate_metadata(asked["auth"])
    for other in ({"source": {"marketplace": "curated"}}, {"bundle": {"upload": "a"}}, {"auth": {"mode": "oauth"}}):
        server = {**typed, **other, "env": {"TEAM": ""}}
        assert asked_again("Notes", server) == server
    saved = {**typed, "env": {"TEAM": ""}, "auth": {**asked["auth"], "bindings": asked["auth"]["bindings"][:1]}}
    assert asked_again("Notes", saved)["auth"] == asked["auth"]  # A key already kept elsewhere stays what it was.


def test_an_app_whose_key_is_in_this_computers_key_store_is_to_be_signed_in_to_again():
    server = {"inputs": [{"key": "api_key"}]}
    ready = {"env": {"NOTES_TOKEN": "{api_key}"}, "inputs": server["inputs"]}
    assert without_keys(ready) == (ready, False)
    saved = {**ready, "auth": {"credential_ref": "9f3c1be27a4d4e0c8b6f2a7d51e0c3aa"}}
    assert without_keys(saved) == (saved, True)  # Its key stays in this computer's key store.


@pytest.mark.parametrize("change", [{"args": ["--api-key", LONG]}, {"args": ["run", f"--token={SHORT}"]}, {"url": f"{SITE}/?key={SHORT}"}])
def test_a_package_prepared_for_a_start_command_with_a_key_is_to_be_prepared_again(change):
    plain = {"command": "npx", "args": ["--port", "80"], "env": {"REGION": ""}}
    prepared = {"id": GUID, "digest": "9f3c1be27a4d4e0c8b6f2a7d51e0c3aa"}
    server = {**plain, **change}
    kept, touched = without_keys({**server, "managed_launch": {**prepared, "args": server["args"]}})
    assert touched and "managed_launch" not in kept and "MadeUp" not in json.dumps(kept)
    ready = {**plain, "managed_launch": {**prepared, "args": plain["args"]}}
    assert without_keys(ready) == (ready, False)
    assert without_keys({**ready, "env": {"API_KEY": SHORT}}) == ({**ready, "env": {"API_KEY": ""}}, True)


def _texts(value) -> list[str]:
    if isinstance(value, dict):
        return [text for key, inner in value.items() for text in (key, *_texts(inner))]
    if isinstance(value, list):
        return [text for inner in value for text in _texts(inner)]
    return [str(value)]


@pytest.mark.parametrize("piece", ["a", "a:", "a=b;", "a/", "a1-", "%41", "a ", '\\"', "'a' ", '{"a":', "${", "a:b@", "a://", "token="])
def test_a_long_setting_takes_no_time(piece):
    """100,000 characters of anything: a slow pattern would take minutes."""
    text = (piece * 100_000)[:100_000]
    started = time.perf_counter()
    for value in (text, "https://" + text, "--config=" + text, "x " + text + "'", '{"token": "' + text + '"}'):
        without_keys({"args": [value], "url": value})
    assert time.perf_counter() - started < 5
