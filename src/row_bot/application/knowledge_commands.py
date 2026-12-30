"""Explicit reviewed entity mutations over canonical SQLite and admissions owners.

Passive reads never initialize knowledge stores. Missing commit proof remains
uncertain; receipt reads never repeat a write or run a projection/provider.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlite3 import Row

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import sqlite3
import re
from uuid import UUID

from row_bot import knowledge_views, project_memory
from row_bot.application.client_platform import ClientPlatformError
from row_bot.data_paths import get_memory_db_path
from row_bot.memory_origins import called_before
from row_bot.runtime import admissions

# Closed client capability enum, checked against its canonical owner in tests.
ENTITY_TYPES = ('concept', 'event', 'fact', 'media', 'organisation', 'person', 'place',
                'preference', 'project', 'self_knowledge', 'skill')
_FIELDS = {'entity_type': 64, 'subject': 256, 'description': 32768, 'aliases': 4096, 'tags': 4096}
_COLUMNS = {**_FIELDS, 'id': 128, 'properties': 65536, 'source': 4096, 'created_at': 128, 'updated_at': 128}
_KINDS = {'knowledge.create', 'knowledge.edit', 'knowledge.archive', 'knowledge.restore', 'knowledge.resolve',
          'knowledge.make_general'}
_MAINTENANCE_KINDS = {'knowledge.delete', 'knowledge.delete.bulk', 'knowledge.delete_all', 'knowledge.forget_source'}
_FORGET_KINDS = {'chat', 'document'}
_NAMED = 20  # Memories a forget leaves that its review names; all are counted.


def _error(code='knowledge_unavailable'):
    return ClientPlatformError(code)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', value):
        raise _error('invalid_knowledge_target')
    return value


def _uuid(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
        return value
    except (TypeError, ValueError, AttributeError):
        raise _error('invalid_knowledge_command') from None


def _scope(owner, authority, *, read_only=False):
    if not isinstance(authority, str) or not 1 <= len(authority) <= 256:
        raise _error('action_denied')
    return admissions.keyed_digest({'knowledge_authority': authority, 'owner': owner}, read_only=read_only)


@dataclass(frozen=True)
class _Row:
    value: str


@dataclass(frozen=True)
class _Page:
    schema_version: int
    revision: str
    items: tuple[_Row, ...]
    total: int | None
    next_cursor: str | None
    availability: str


def _rows(identifier=None, *, user=False, ids=None):
    used = 0
    # A batch of ids gets one entity's budget each, as bounded as single reads.
    budget = 256 * 1024 * max(1, len(ids or ()))
    def build(row: Row) -> _Row:
        nonlocal used
        entity = dict(row)
        entity.pop('matched')
        if any(not isinstance(entity.get(k), str) or len(entity[k]) > bound for k, bound in _COLUMNS.items()):
            raise ValueError('Entity exceeds editing budget')
        raw = json.dumps(entity, ensure_ascii=True)
        used += len(raw)
        if used > budget:
            raise ValueError('Entity review exceeds budget')
        return _Row(raw)
    columns = ','.join(f'substr("{key}",1,{bound + 1}) "{key}"' for key, bound in _COLUMNS.items())
    # A broad SQL prefilter admits every normalized User/alias candidate; Python
    # applies the canonical whitespace rule without an unbounded full row load.
    if user:
        where, params = "instr(lower(subject),'user') OR instr(lower(aliases),'user')", ()
    elif ids is not None:
        where, params = f"id IN ({','.join('?' * len(ids))})", tuple(_id(item) for item in ids)
    else:
        where, params = 'id=?', (_id(identifier),)
    page = knowledge_views._read(get_memory_db_path(create_parent=False), {'entities': ' '.join(_COLUMNS)},
        f'SELECT {columns},1 matched FROM entities WHERE {where} ORDER BY (entity_type=\'person\') DESC,updated_at DESC,id',
        params, build, _Page, 'entity-editor', 0, None, 1000)
    if page.availability == 'unavailable' or page.next_cursor:
        raise _error()
    rows = [json.loads(row.value) for row in page.items]
    if user:
        rows = [row for row in rows if any(' '.join(value.lower().split()) == 'user'
                for value in [row['subject'], *row['aliases'].split(',')])]
    return rows


def _entity(identifier):
    values = _rows(identifier)
    return values[0] if values else None


def _entities(identifiers) -> dict:
    """Entities by id, read 200 at a time (the wiki inventory lists hundreds)."""
    wanted = list(dict.fromkeys(identifiers))
    found = {}
    for start in range(0, len(wanted), 200):
        found.update((row['id'], row) for row in _rows(ids=wanted[start:start + 200]))
    return found


def _props(entity):
    try:
        props = json.loads(entity['properties'])
        if not isinstance(props, dict):
            raise ValueError
        return props
    except (ValueError, RecursionError):
        raise _error() from None


def _public(entity):
    props = _props(entity)
    status = props.get('status', 'active')
    if status not in {'active', 'archived', 'needs_review', 'superseded'}:
        status = 'active'
    return {'id': _id(entity['id']), 'revision': _digest(entity),
            'fields': {k: entity[k] for k in _FIELDS}, 'status': status,
            'created_at': entity['created_at'], 'updated_at': entity['updated_at'],
            'saved_state': 'saved', 'projection_state': 'unknown'}


def read_entity_editor(entity_id: str | None, *, validate: Callable[[], None]) -> dict:
    validate()
    entity = _entity(entity_id) if entity_id is not None else None
    if entity_id is not None and entity is None:
        raise _error('knowledge_missing')
    result = {'schema_version': 1, 'entity': _public(entity) if entity else None,
              'entity_types': list(ENTITY_TYPES)}
    validate()
    return result


def _fields(value):
    if not isinstance(value, dict) or value.keys() != _FIELDS.keys():
        raise _error('invalid_knowledge_fields')
    for name, limit in _FIELDS.items():
        if (not isinstance(value[name], str) or len(value[name]) > limit or '\0' in value[name]
                or any(0xD800 <= ord(char) <= 0xDFFF for char in value[name])):
            raise _error('invalid_knowledge_fields')
    result = {key: item.strip() for key, item in value.items()}
    if not result['subject'] or result['entity_type'] not in ENTITY_TYPES:
        raise _error('invalid_knowledge_fields')
    return result


def _review(kind, payload):
    if kind not in _KINDS or not isinstance(payload, dict):
        raise _error('invalid_knowledge_command')
    fields = _fields(payload.get('fields')) if kind in {'knowledge.create', 'knowledge.edit'} else None
    identifier = payload.get('entity_id')
    entity = None
    if kind == 'knowledge.create':
        if identifier is not None:
            raise _error('invalid_knowledge_target')
        if ' '.join(fields['subject'].lower().split()) == 'user':
            matches = _rows(user=True)
            entity = matches[0] if matches else None
    else:
        entity = _entity(_id(identifier))
        if entity is None:
            raise _error('knowledge_missing')
        if payload.get('revision') != _digest(entity):
            raise _error('knowledge_changed')
        status = _public(entity)['status']
        if (kind == 'knowledge.restore' and status != 'archived') or (kind == 'knowledge.resolve' and status != 'needs_review'):
            raise _error('knowledge_changed')
        if kind == 'knowledge.make_general':
            projects = project_memory.Scopes().of(entity)
            if projects is None:
                raise _error()
            if not projects:
                raise _error('knowledge_changed')
    review = {'schema_version': 1, 'action': kind, 'entity_id': identifier,
              'revision': _digest(entity), 'fields_digest': _digest(fields),
              'reuse_entity_id': entity['id'] if kind == 'knowledge.create' and entity else None}
    return review, entity, fields


def read_knowledge_review(kind: str, payload: dict, *, validate: Callable[[], None]) -> dict:
    validate()
    review, _, _ = _review(kind, deepcopy(payload))
    validate()
    return review


def public_receipt(saved: dict) -> dict:
    command_id = _uuid(saved.get('command_id'))
    if saved.get('status') == 'rejected' and saved.get('code') == 'knowledge_changed':
        return {'command_id': command_id, 'status': 'rejected', 'code': 'knowledge_changed'}
    if (saved.get('status') != 'completed' or saved.get('saved_state') != 'saved'
            or saved.get('projection_state') not in {'pending', 'unknown'} or type(saved.get('reused')) is not bool
            or not isinstance(saved.get('revision'), str) or not re.fullmatch(r'[a-f0-9]{64}', saved['revision'])):
        raise _error('knowledge_operation_unavailable')
    return {'command_id': command_id, 'status': 'completed', 'entity_id': _id(saved.get('entity_id')),
            'revision': saved['revision'], 'saved_state': 'saved', 'projection_state': saved['projection_state'],
            'reused': saved['reused']}


def read_knowledge_command(*, owner_id: str, authority_id: str, command_id: str, validate: Callable[[], None]) -> dict:
    validate()
    metadata = admissions.read_command_metadata(owner_id, _uuid(command_id))
    saved = admissions.read_command_receipt(owner_id, command_id)
    if (not metadata or metadata['target'] != 'knowledge' or metadata['type'] not in _KINDS
            or not saved or saved.get('command_id') != command_id or not isinstance(saved.get('_knowledge'), dict)
            or saved['_knowledge'].get('scope') != _scope(owner_id, authority_id, read_only=True)):
        raise _error('knowledge_operation_unavailable')
    if saved.get('status') not in {'completed', 'rejected'}:
        result = {'command_id': command_id, 'status': 'partial', 'code': 'knowledge_outcome_uncertain'}
    else:
        result = public_receipt(saved)
    validate()
    return result


def execute_knowledge_command(command: dict, *, owner_id: str, authority_id: str, key: str,
        validate: Callable[[], None], validate_action: Callable[[str], None],
        validate_review: Callable[[dict, dict], None]) -> dict:
    validate()
    command = deepcopy(command)
    command_id = _uuid(command.get('command_id'))
    kind, payload = command.get('type'), command.get('payload')
    if kind not in _KINDS or not isinstance(payload, dict):
        raise _error('invalid_knowledge_command')
    expected = {'entity_id', 'revision', 'review_id'} | ({'fields'} if kind in {'knowledge.create', 'knowledge.edit'} else set())
    if payload.keys() != expected:
        raise _error('invalid_knowledge_command')
    if admissions.read_command_metadata(owner_id, command_id) is not None:
        try:
            admissions.claim_command(owner_id, key, command, 'knowledge')
        except admissions.AdmissionError as error:
            if str(error) != 'operation_uncertain':
                raise _error(str(error)) from error
        return read_knowledge_command(owner_id=owner_id, authority_id=authority_id, command_id=command_id, validate=validate)
    review, original, fields = _review(kind, payload)
    if payload['revision'] != review['revision']:
        raise _error('knowledge_changed')
    def authority() -> None:
        validate()
        validate_action(kind)
        validate_review(command, review)
    authority()
    try:
        prior = admissions.claim_command(owner_id, key, command, 'knowledge')
    except admissions.AdmissionError as error:
        if str(error) != 'operation_uncertain':
            raise _error(str(error)) from error
        return read_knowledge_command(owner_id=owner_id, authority_id=authority_id, command_id=command_id, validate=validate)
    if prior is not None:
        return read_knowledge_command(owner_id=owner_id, authority_id=authority_id, command_id=command_id, validate=validate)
    proof = {'scope': _scope(owner_id, authority_id)}
    admissions.command_progress(owner_id, key, {'command_id': command_id, 'status': 'effect_started', '_knowledge': proof})
    # Only an authorized explicit write initializes the canonical store.
    from row_bot import knowledge_graph as kg, memory_evolution as evolution
    with kg.projection_batch(drain_on_exit=False):
        if kind == 'knowledge.create':
            proposed = {**fields, 'source': 'live', 'properties': '{}'}
            props = evolution.user_modified_properties(proposed, source_context={'surface': 'knowledge_client', 'action': 'create'})
            entity = kg.save_entity(**fields, properties=props, entity_id=UUID(command_id).hex[:12],
                                    expected_user=original, validate=authority)
        elif kind == 'knowledge.edit':
            props = evolution.user_modified_properties(original, source_context={'surface': 'knowledge_client', 'action': 'save'})
            entity = kg.update_entity(original['id'], **fields, properties=props, expected_entity=original, validate=authority)
        elif kind == 'knowledge.make_general':
            entity = kg.update_entity(original['id'], original.get('description') or '',
                                      properties=project_memory.make_general(json.loads(original.get('properties') or '{}'),
                                                                             original.get('source') or ''),
                                      expected_entity=original, validate=authority)
        elif kind == 'knowledge.archive':
            entity = evolution.set_status(original['id'], 'archived', reason='Archived from Knowledge UI', actor='manual',
                                          expected_entity=original, validate=authority)
        else:
            entity = evolution.mark_user_modified(original['id'], status='active', actor='manual',
                source_context={'surface': 'knowledge_client', 'action': 'resolve_review' if kind == 'knowledge.resolve' else 'restore'},
                expected_entity=original, validate=authority)
        if entity is None:
            result = {'command_id': command_id, 'status': 'rejected', 'code': 'knowledge_changed', '_knowledge': proof}
            admissions.complete_command(owner_id, key, result)
            return public_receipt(result)
        if kind in {'knowledge.create', 'knowledge.edit'} and not (kind == 'knowledge.create' and original):
            authority()
            evolution.append_journal('user_modified', entity_id=entity['id'], actor='manual',
                reason='high_authority_update', source=entity.get('source', ''), new_status='active')
    result = {'command_id': command_id, 'status': 'completed', 'entity_id': entity['id'], 'revision': _digest(entity),
              'saved_state': 'saved', 'projection_state': 'unknown' if kind == 'knowledge.create' and original else 'pending',
              'reused': bool(kind == 'knowledge.create' and original), '_knowledge': proof}
    # Save proof before final authority check; revocation cannot erase a committed outcome.
    admissions.complete_command(owner_id, key, result)
    validate()
    return public_receipt(result)


def _forget_source(value) -> dict:
    if (not isinstance(value, dict) or set(value) != {'kind', 'id'} or value['kind'] not in _FORGET_KINDS
            or not isinstance(value['id'], str) or not re.fullmatch(r'[A-Za-z0-9:_.-]{1,128}', value['id'])):
        raise _error('invalid_knowledge_command')
    return {'kind': value['kind'], 'id': value['id']}


def _maintenance_intent(kind: str, payload: dict) -> dict:
    if kind not in _MAINTENANCE_KINDS or not isinstance(payload, dict):
        raise _error('invalid_knowledge_command')
    if kind == 'knowledge.forget_source':
        # Forget by source (5.6 F2): the catalog revision is the selection's, and the source names it.
        if set(payload) != {'catalog_revision', 'targets', 'source'} or payload.get('targets') != []:
            raise _error('invalid_knowledge_command')
        catalog_revision = payload.get('catalog_revision')
        if not isinstance(catalog_revision, str) or not re.fullmatch(r'[a-f0-9]{64}', catalog_revision):
            raise _error('invalid_knowledge_command')
        return {'catalog_revision': catalog_revision, 'targets': [], 'source': _forget_source(payload['source'])}
    if set(payload) != {'catalog_revision', 'targets'}:
        raise _error('invalid_knowledge_command')
    catalog_revision = payload.get('catalog_revision')
    if not isinstance(catalog_revision, str) or not re.fullmatch(r'[a-f0-9]{64}', catalog_revision):
        raise _error('invalid_knowledge_command')
    raw_targets = payload.get('targets')
    if not isinstance(raw_targets, list) or len(raw_targets) > 100:
        raise _error('invalid_knowledge_command')
    targets = []
    seen = set()
    for item in raw_targets:
        if not isinstance(item, dict) or set(item) != {'entity_id', 'revision'}:
            raise _error('invalid_knowledge_command')
        identifier = _id(item.get('entity_id'))
        revision = item.get('revision')
        if not isinstance(revision, str) or not re.fullmatch(r'[a-f0-9]{64}', revision) or identifier in seen:
            raise _error('invalid_knowledge_command')
        seen.add(identifier)
        targets.append({'entity_id': identifier, 'revision': revision})
    if kind == 'knowledge.delete' and len(targets) != 1:
        raise _error('invalid_knowledge_command')
    if kind == 'knowledge.delete.bulk' and not 1 <= len(targets) <= 100:
        raise _error('invalid_knowledge_command')
    if kind == 'knowledge.delete_all' and targets:
        raise _error('invalid_knowledge_command')
    return {'catalog_revision': catalog_revision, 'targets': targets}


def read_knowledge_maintenance_review(kind: str, payload: dict, *, validate: Callable[[], None]) -> dict:
    validate()
    intent = _maintenance_intent(kind, deepcopy(payload))
    if kind == 'knowledge.forget_source':
        review = _forget_review(intent)
        validate()
        return review
    page = knowledge_views.list_saved_entities(limit=1)
    if page.availability not in {'available', 'missing'} or page.revision != intent['catalog_revision']:
        raise _error('knowledge_changed')
    if kind != 'knowledge.delete_all':
        for target in intent['targets']:
            detail = knowledge_views.read_saved_entity_detail(target['entity_id'])
            if detail.availability != 'available' or detail.revision != target['revision']:
                raise _error('knowledge_changed')
    from row_bot import wiki_vault

    review = {
        'schema_version': 1,
        'action': kind,
        **intent,
        'entity_count': page.total or 0 if kind == 'knowledge.delete_all' else len(intent['targets']),
        'vault': _vault_leaves(
            wiki_vault.saved_entities_read_only() if kind == 'knowledge.delete_all'
            else [row for row in wiki_vault.saved_entities_read_only()
                  if row['id'] in {target['entity_id'] for target in intent['targets']}]),
        'side_effects': (
            ['entities', 'relations', 'lexical_index', 'vector_index', 'managed_wiki_files']
            if kind == 'knowledge.delete_all'
            else ['entities', 'relations', 'lexical_index', 'vector_index', 'managed_wiki_files']
        ),
    }
    review['action_digest'] = _digest(review)
    validate()
    return review


def _vault_leaves(entities, *, forgotten: bool = False) -> dict | None:
    """What of the wiki vault stays when these memories go, for the dialog to say; None when nothing does. For
    memories already *forgotten*, what stays when their copies are deleted now, as that deletion itself tells."""
    from row_bot import wiki_vault

    failed: list[str] = []
    try:
        leaves = wiki_vault.deletion_leaves(entities)
        if forgotten:
            left = wiki_vault.copies_left([str(row['id']) for row in entities])
            leaves, failed = {**leaves, 'unsynced': left.edited, 'whole': left.stay, 'away': left.away}, left.failed
    except (OSError, ValueError, sqlite3.Error):
        raise _error() from None  # Never a dialog that says everything goes when it can't be told.
    if failed:  # In use now: it couldn't be deleted, so nothing is asked.
        raise _error('knowledge_copy_not_deleted')
    if not any(leaves.values()):
        return None
    return {'folder': wiki_vault.NOTES_FOLDER, **{name: [item[:512] for item in items[:5]] for name, items in leaves.items()},
            **{f'{name}_count': len(items) for name, items in leaves.items()}}


def _kept(row: dict, put_back) -> dict:
    return {'entity_id': str(row['id']), 'subject': str(row.get('subject') or '')[:256],
            'called_before': called_before(row)[:256], 'put_back': row['id'] in put_back}


def _forget_review(intent: dict) -> dict:
    """The count first: what forgetting this chat or document takes, from a passive snapshot. Its catalog revision
    is the selection's own, so the run forgets exactly this or refuses (``knowledge_changed``)."""
    source = intent['source']
    try:
        availability, selection = knowledge_views.read_source_selection(source['kind'], source['id'])
    except knowledge_views.KnowledgeViewError as error:
        raise _error('knowledge_forget_too_many' if error.code == 'knowledge_forget_too_many'
                     else 'invalid_knowledge_command') from None
    if availability == 'missing':
        selection = knowledge_views.SourceSelection(source['kind'], source['id'], (), (), (), (), frozenset(), (), 0,
                                                    hashlib.sha256(b'missing').hexdigest())
    elif availability != 'available' or selection is None:
        raise _error()
    review = {
        'schema_version': 1,
        'action': 'knowledge.forget_source',
        'catalog_revision': selection.revision,
        'targets': [],
        'source': source,
        'entity_count': len(selection.entities),
        'link_count': len(selection.links),
        'kept_elsewhere_count': len(selection.kept),
        # By name, so each can be opened: those whose Put it back goes with this forget first.
        'kept': [_kept(row, selection.put_back)
                 for row in sorted(selection.kept, key=lambda row: row['id'] not in selection.put_back)[:_NAMED]],
        'put_back_elsewhere': [_kept(row, selection.put_back) for row in selection.put_back_elsewhere[:_NAMED]],
        'returning_count': len(selection.returning),
        'returning': [str(row.get('subject') or '')[:256] for row in selection.returning[:5]],
        'unrecorded_count': selection.unrecorded,
        'subjects': [str(row.get('subject') or '')[:256] for row in selection.entities[:5]],
        'vault': _vault_leaves(dict(row) for row in selection.entities),
        'side_effects': ['entities', 'relations', 'lexical_index', 'vector_index', 'managed_wiki_files'],
    }
    review['action_digest'] = _digest(review)
    return review


def _maintenance_public(saved: dict) -> dict:
    command_id = _uuid(saved.get('command_id'))
    status = saved.get('status')
    if status not in {'completed', 'partial', 'rejected'}:
        raise _error('knowledge_operation_unavailable')
    lists = {name: saved.get(name, []) for name in ('deleted', 'stale', 'missing')}
    if any(not isinstance(value, list) for value in lists.values()):
        raise _error('knowledge_operation_unavailable')
    # A receipt names at most 100 of each and counts them all: Delete all on
    # a store over 100 entries otherwise failed to confirm (B283).
    result = {
        'command_id': command_id,
        'status': status,
        'action': saved.get('action'),
        **{name: value[:100] for name, value in lists.items()},
        **{f'{name}_count': len(value) for name, value in lists.items()},
        'cleanup': saved.get('cleanup', {}),
        'code': saved.get('code'),
    }
    if saved.get('action') == 'knowledge.forget_source':
        result['links_deleted_count'] = int(saved.get('links_deleted') or 0)
        result['undo_until'] = saved.get('undo_until') if isinstance(saved.get('undo_until'), str) else None
    if result['action'] not in _MAINTENANCE_KINDS:
        raise _error('knowledge_operation_unavailable')
    if not isinstance(result['cleanup'], dict):
        raise _error('knowledge_operation_unavailable')
    return result


def read_knowledge_maintenance_command(*, owner_id: str, command_id: str, validate: Callable[[], None]) -> dict:
    validate()
    command_id = _uuid(command_id)
    metadata = admissions.read_command_metadata(owner_id, command_id)
    saved = admissions.read_command_receipt(owner_id, command_id)
    if not metadata or metadata['target'] != 'knowledge:maintenance' or metadata['type'] not in _MAINTENANCE_KINDS or not saved:
        raise _error('knowledge_operation_unavailable')
    if saved.get('status') not in {'completed', 'partial', 'rejected'}:
        saved = {
            'command_id': command_id, 'status': 'partial', 'action': metadata['type'],
            'deleted': [], 'stale': [], 'missing': [], 'cleanup': {},
            'code': 'knowledge_outcome_uncertain',
        }
    validate()
    return _maintenance_public(saved)


def execute_knowledge_maintenance_command(
    command: dict,
    *,
    owner_id: str,
    key: str,
    validate: Callable[[], None],
    validate_review: Callable[[dict, dict], None],
) -> dict:
    validate()
    command = deepcopy(command)
    command_id = _uuid(command.get('command_id'))
    kind = command.get('type')
    payload = command.get('payload')
    if kind not in _MAINTENANCE_KINDS or not isinstance(payload, dict):
        raise _error('invalid_knowledge_command')
    names = {'catalog_revision', 'targets'} | ({'source'} if kind == 'knowledge.forget_source' else set())
    if set(payload) != names | {'action_digest', 'review_id'}:
        raise _error('invalid_knowledge_command')
    intent = _maintenance_intent(kind, {key: payload[key] for key in names})
    if admissions.read_command_metadata(owner_id, command_id) is not None:
        try:
            admissions.claim_command(owner_id, key, command, 'knowledge:maintenance')
        except admissions.AdmissionError as error:
            if str(error) != 'operation_uncertain':
                raise _error(str(error)) from error
        return read_knowledge_maintenance_command(owner_id=owner_id, command_id=command_id, validate=validate)
    review = read_knowledge_maintenance_review(kind, intent, validate=validate)
    if payload.get('action_digest') != review['action_digest']:
        raise _error('knowledge_changed')
    validate_review(command, review)
    initial = {
        'command_id': command_id, 'status': 'partial', 'action': kind, 'deleted': [],
        'stale': [], 'missing': [], 'cleanup': {}, 'code': 'knowledge_outcome_uncertain',
    }
    try:
        replay = admissions.claim_command(owner_id, key, command, 'knowledge:maintenance', exclusive_target=True, initial_result=initial)
    except admissions.AdmissionError as error:
        raise _error(str(error)) from error
    if replay is not None:
        return _maintenance_public(replay)
    try:
        from row_bot import knowledge_graph as kg

        if kind == 'knowledge.forget_source':
            # The kept copy for Undo is named by the command, so its receipt finds it again.
            outcome = kg.forget_reviewed_source(
                intent['source']['kind'], intent['source']['id'], selection_revision=intent['catalog_revision'],
                hold_id=UUID(command_id).hex, validate=validate)
        else:
            outcome = kg.delete_reviewed_entities(
                {item['entity_id']: item['revision'] for item in intent['targets']},
                catalog_revision=intent['catalog_revision'],
                delete_all=kind == 'knowledge.delete_all',
                validate=validate,
            )
        partial = bool(outcome['stale'] or outcome['missing'] or 'failed' in outcome['cleanup'].values())
        result = {
            'command_id': command_id,
            'status': 'partial' if partial else 'completed',
            'action': kind,
            **outcome,
            'code': 'knowledge_cleanup_partial' if partial else None,
        }
    except ValueError as exc:
        if str(exc) == 'knowledge_changed':
            result = {**initial, 'status': 'rejected', 'code': 'knowledge_changed'}
        else:
            result = initial
    except Exception:
        result = initial
    saved = admissions.complete_command(owner_id, key, result)
    return _maintenance_public(saved)


def undo_forget_source(*, command_id: str, validate: Callable[[], None]) -> dict:
    """Undo a forget-by-source for 30 days: put back exactly what it kept (rows, links and recall stamps). It is
    found by the forget's command id, from any of the person's windows; twice is once."""
    validate()
    command_id = _uuid(command_id)
    from row_bot import knowledge_graph as kg

    try:
        result = kg.bring_back_forgotten(UUID(command_id).hex, validate=validate)
    except ValueError as error:
        code = str(error)
        raise _error(code if code in {'knowledge_undo_expired', 'knowledge_operation_unavailable'}
                     else 'knowledge_operation_unavailable') from None
    validate()
    return {'command_id': command_id, **result}


def _when(moment: float) -> str:
    return datetime.fromtimestamp(moment).astimezone().isoformat(timespec='seconds')


def read_forget_copies(*, kind: str, source_id: str, validate: Callable[[], None]) -> dict:
    """What can still be brought back from one chat's or document's forgets: each kept copy's counts and how
    long it is kept (no dates while a wrong clock makes them nonsense). Never what a copy holds."""
    validate()
    from row_bot import knowledge_graph as kg
    from row_bot.knowledge_views import _FORGET_SOURCE_ID

    if kind not in {'chat', 'document'} or not isinstance(source_id, str) or not _FORGET_SOURCE_ID.fullmatch(
            source_id):
        raise _error('invalid_knowledge_query')
    copies = [{'command_id': str(UUID(item['hold_id'])), 'forgotten_count': item['entity_count'],
               'link_count': item['link_count'], 'forgotten_at': _when(item['forgotten_at']) if item['dated'] else None,
               'keep_until': _when(item['undo_until']) if item['dated'] else None} for item in kg.forgotten_copies(kind, source_id)[:50]]
    validate()
    return {'schema_version': 1, 'copies': copies}


def read_forget_copy(*, command_id: str, validate: Callable[[], None]) -> dict:
    """What stays in the wiki vault when a forget's kept copy is deleted now, for the dialog that asks first."""
    validate()
    command_id = _uuid(command_id)
    from row_bot import knowledge_graph as kg

    try:
        entities = kg.forgotten_copy_entities(UUID(command_id).hex)
    except (OSError, ValueError):
        raise _error() from None
    if entities is None:
        raise _error('knowledge_undo_expired')
    vault = _vault_leaves(entities, forgotten=True)
    validate()
    return {'command_id': command_id, 'vault': vault}


def delete_forget_copy(*, command_id: str, validate: Callable[[], None]) -> dict:
    """Delete a forget's kept copy now, in the wiki vault too, so what was forgotten is gone today rather than in 30
    days. Twice is once; Undo of it is then refused (``knowledge_undo_expired``)."""
    validate()
    command_id = _uuid(command_id)
    from row_bot import knowledge_graph as kg

    try:
        result = kg.delete_forgotten_copy(UUID(command_id).hex)
    except ValueError as error:  # Still there (a file held open, say): never reported as deleted.
        code = str(error)
        raise _error(code if code == 'knowledge_copy_not_deleted' else 'knowledge_operation_unavailable') from None
    return {'command_id': command_id, 'status': result['status'],
            **{name: [item[:512] for item in result[name][:5]] for name in ('stays', 'away')},
            **{f'{name}_count': len(result[name]) for name in ('stays', 'away')}}
