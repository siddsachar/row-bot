"""A memory's provenance over the client API (5.6 F1): read only, typed by the wire contract."""
# ruff: noqa: F811 -- shared isolated fixtures.
import json

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap
from tests.subsystem.knowledge_graph.test_knowledge_projection_recovery import projection_stack  # noqa: F401

pytestmark = pytest.mark.subsystem
BASE = '/api/v1/knowledge/entities'


def test_provenance_reads_origin_and_uses_and_changes_nothing(service, projection_stack, tmp_path):
    kg = projection_stack[0]
    saved = kg.save_entity('preference', 'Vegetarian', 'Eats no meat.', source='import:chatgpt',
                           properties={'source_context': {'kind': 'import', 'display_name': 'ChatGPT'}})
    (tmp_path / 'data' / 'memory_recall_trace.json').write_text(json.dumps([
        {'ts': '2026-12-24T09:00:00', 'allowed': True, 'thread_id': 'gone-chat', 'runtime_surface': 'chat',
         'selected_ids': [saved['id']]},
    ]), encoding='utf-8')
    before = kg.get_entity(saved['id'])
    with _client(service) as client:
        _, headers = bootstrap(client)
        response = client.get(f"{BASE}/{saved['id']}/provenance", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body['availability'] == 'available' and body['entity_id'] == saved['id']
        assert (body['origin'], body['app_label']) == ('import', 'ChatGPT')
        assert body['conversation'] is None and body['document'] is None
        assert body['uses'] == [{'timestamp': '2026-12-24T09:00:00', 'surface': 'chat',
                                 'conversation': {'id': '', 'name': '', 'state': 'deleted'}}]
        detail = client.get(f"{BASE}/{saved['id']}", headers=headers).json()
        assert body['revision'] == detail['revision']

        missing = client.get(f'{BASE}/no-such-memory/provenance', headers=headers)
        assert missing.status_code == 200 and missing.json()['availability'] == 'missing'
        assert client.get(f'{BASE}/bad%20id/provenance', headers=headers).status_code in {400, 422}
        assert client.get(f"{BASE}/{saved['id']}/provenance").status_code in {401, 403}
    assert kg.get_entity(saved['id']) == before
