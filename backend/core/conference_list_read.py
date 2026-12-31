"""Read-only, request-scoped batch plan for the complete conference list.

The detail and command serializers deliberately keep their fresh ORM reads.
Never reuse these prefetched snapshots when checking or updating custody.
"""
from django.db.models import Prefetch

from .models import (Asset, Conference, PhysicalMovement, QuantityAllocation,
                     QuantityMovement, TruckChallan, TruckManifestEntry)


def consumable_asset_ids(instance, ledger_ids):
    ids = set(ledger_ids)
    if isinstance(instance.consumable_data, dict):
        ids.update(instance.consumable_data)
    return {int(key) for key in ids if str(key).isdigit()}


def detailed_assets():
    # SimpleAssetSerializer also computes owner management and converted LED
    # panel valuation. Join both chains, including nullable relations.
    return Asset.objects.select_related('subrental_company', 'led_panel_record__case__source_asset')


def load_conference_list():
    quantities = QuantityAllocation.objects.order_by('asset_id').prefetch_related(
        Prefetch('movements', queryset=QuantityMovement.objects.filter(
            action__in=['dispatch', 'transfer_in']).order_by('created_at', 'pk'),
            to_attr='_list_arrivals'),
    )
    trucks = TruckChallan.objects.order_by('truck_number').prefetch_related(
        Prefetch('assets', queryset=detailed_assets()),
    )
    conferences = list(Conference.objects.select_related('truck_manifest').prefetch_related(
        'assets', 'crosscheck_assets', 'staged_assets', 'requirements', 'assigned_employees',
        Prefetch('challan_assets', queryset=detailed_assets()),
        Prefetch('truck_challans', queryset=trucks),
        'challan_documents__lines',
        Prefetch('quantity_allocations', queryset=quantities, to_attr='_list_quantities'),
        Prefetch('consumable_allocations', to_attr='_list_consumables'),
        Prefetch('physical_movements', queryset=PhysicalMovement.objects.filter(
            action__in=['dispatch', 'transfer_in']).order_by('created_at', 'pk'),
            to_attr='_list_physical_arrivals'),
        Prefetch('truck_manifest__entries', queryset=TruckManifestEntry.objects.order_by(
            'truck_id', 'master_line_id'), to_attr='_list_entries'),
    ).order_by('-start_date'))

    # Include both authoritative allocation rows and historical JSON-only
    # consumable ids, exactly as the non-batched serializer does.
    ids = set()
    for event in conferences:
        ids.update(a.asset_id for a in event._list_quantities)
        ids.update(consumable_asset_ids(event, (str(a.asset_id) for a in event._list_consumables)))
    by_id = {}
    ordered_ids = sorted(ids)
    # Bound the size of the asset-id SQL parameter list for larger inventories.
    for offset in range(0, len(ordered_ids), 1000):
        by_id.update((asset.pk, asset) for asset in detailed_assets().filter(
            pk__in=ordered_ids[offset:offset + 1000]))
    return conferences, by_id
