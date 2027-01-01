"""Request-scoped custody inputs for the inventory list only.

The authoritative availability calculation remains in custody.available_quantity.
No result is cached across requests or used by mutation/settlement commands.
"""
from collections import defaultdict

from .models import Conference, ConsumableAllocation, QuantityAllocation, StaffAllocation


# Bound SELECT parameter counts even for installations with large scan indexes.
_ID_BATCH_SIZE = 900


def _batches(ids):
    ids = sorted(ids)
    for offset in range(0, len(ids), _ID_BATCH_SIZE):
        yield ids[offset:offset + _ID_BATCH_SIZE]


def _memberships(through, ids):
    for batch in _batches(ids):
        yield from through.objects.filter(asset_id__in=batch).order_by(
            'asset_id', 'conference_id'
        ).values_list('asset_id', 'conference_id', 'conference__is_audit', 'conference__name')


def prepare_inventory_read(rows):
    root_ids = {row.pk for row in rows}
    bulk_ids = {row.pk for row in rows if row.quantity_tracking or row.quantity != 1 or row.type == 'Consumables'}
    consumable_ids = {row.pk for row in rows if row.type == 'Consumables'}
    reusable_ids = bulk_ids - consumable_ids
    all_ids = root_ids | {child.pk for row in rows for child in row.sub_assets.all()}

    names = {}
    active, unchecked, staged = defaultdict(set), defaultdict(set), defaultdict(set)
    physical_consumables = set()
    # Assigned non-audit events take precedence over crosscheck, and within
    # each relation the original lookup picked the lowest event primary key.
    # An empty conference name still means an actual physical membership.
    for through, ids, target, show_name in (
        (Conference.assets.through, all_ids, active, True),
        (Conference.crosscheck_assets.through, all_ids, unchecked, True),
        (Conference.staged_assets.through, bulk_ids, staged, False),
    ):
        for asset_id, event_id, is_audit, name in _memberships(through, ids):
            if asset_id in consumable_ids:
                physical_consumables.add(asset_id)
            if is_audit:
                continue
            if show_name:
                names.setdefault(asset_id, name)
            if asset_id in bulk_ids:
                target[asset_id].add(event_id)

    staff_open = set()
    for batch in _batches(root_ids):
        staff_open.update(StaffAllocation.objects.filter(
            asset_id__in=batch, returned_at__isnull=True
        ).values_list('asset_id', flat=True))

    tracked, held = defaultdict(set), defaultdict(int)
    for batch in _batches(reusable_ids):
        for asset_id, event_id, reserved, dispatched, unchecked_qty in (
            QuantityAllocation.objects.filter(asset_id__in=batch).values_list(
                'asset_id', 'conference_id', 'reserved', 'dispatched', 'awaiting_verification'
            )
        ):
            tracked[asset_id].add(event_id)
            held[asset_id] += reserved + dispatched + unchecked_qty
    for batch in _batches(consumable_ids):
        for asset_id, event_id, requested, state in (
            ConsumableAllocation.objects.filter(asset_id__in=batch).values_list(
                'asset_id', 'conference_id', 'requested', 'state'
            )
        ):
            tracked[asset_id].add(event_id)
            if state != 'settled':
                held[asset_id] += requested

    # Match legacy_usage's conservative rules, including malformed truthy
    # JSON, exact string asset keys, and historical audit memberships.
    # Read each conference payload once instead of once per consumable.
    malformed_events = set()
    legacy_events = defaultdict(set)
    if consumable_ids:
        keys = {str(asset_id): asset_id for asset_id in consumable_ids}
        for event_id, data in Conference.objects.order_by().values_list(
            'pk', 'consumable_data'
        ).iterator(chunk_size=500):
            if not isinstance(data, dict):
                if data:
                    malformed_events.add(event_id)
                continue
            for key, entry in data.items():
                if key in keys and entry and (not isinstance(entry, dict) or entry.get('requested')):
                    legacy_events[keys[key]].add(event_id)

    states = {}
    for asset_id in root_ids:
        bulk_state = None
        if asset_id in bulk_ids:
            if asset_id in consumable_ids:
                unknown = (asset_id in physical_consumables
                           or not malformed_events.issubset(tracked[asset_id])
                           or not legacy_events[asset_id].issubset(tracked[asset_id]))
            else:
                unknown = bool((active[asset_id] | unchecked[asset_id] | staged[asset_id]) - tracked[asset_id])
            bulk_state = {
                'legacy_quantity_unknown': unknown,
                'held_quantity': held[asset_id],
                'active_event_ids': active[asset_id],
                'unchecked_event_ids': unchecked[asset_id],
            }
        states[asset_id] = {
            'staff_open': asset_id in staff_open,
            'current_conference': names.get(asset_id),
            'bulk_state': bulk_state,
        }

    return {
        'conference_names': {asset_id: names.get(asset_id) for asset_id in all_ids},
        'availability': states,
    }
