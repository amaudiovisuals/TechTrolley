"""Deterministic synthetic workload. Never run against an existing database."""
from datetime import date, datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

def seed(n):
    from django.contrib.auth.models import User
    from rest_framework.authtoken.models import Token
    from core.models import Asset, CompanySettings, Conference, Employee, SubrentalCompany
    # Override default branding fields, even though this isn't real customer data.
    CompanySettings.objects.all().delete()
    CompanySettings.objects.create(name="Synthetic Performance Lab", address="Synthetic",
                                   phone="", email="lab@example.test", gst_number="",
                                   website="", powered_by_name="Synthetic Lab", challan_prefix="TEST")
    suppliers = SubrentalCompany.objects.bulk_create([
        SubrentalCompany(name=f"Synthetic supplier {i:02}", inventory_mode="shared_warehouse")
        for i in range(1, 21)])
    tokens = []
    for i in range(50):
        user = User.objects.create_user(username=f"perf-user-{i:02}", email=f"perf-{i:02}@example.test")
        Employee.objects.create(user=user, name=f"Synthetic employee {i:02}",
                                employee_id=f"PERF-EMP-{i:02}", department="Lab",
                                email=user.email, phone="")
        tokens.append(Token.objects.create(user=user).key)
    categories = ["Projectors", "Laptops", "Cameras", "Monitors", "Microphones",
                  "Audio Mixers", "Speakers & Audio", "Cable", "Peripherals", "Lighting & LED"]
    assets = Asset.objects.bulk_create([
        Asset(sku=f"PERF-{i:07}", serial_number=f"SER-PERF-{i:07}",
              alias_name=f"{categories[i % len(categories)]} model {i % 50:02}",
              type=categories[i % len(categories)], description="Synthetic equipment",
              qr_code=f"PERF-{i:07}", barcode=f"PERF-{i:07}", is_barcode_added=True,
              purchased_date=date(2024, 4, 1), item_price="1000.00",
              subrental_company_id=None if i % 5 < 3 else suppliers[(i // 5) % 20].pk)
        for i in range(n)], batch_size=250)
    count = 20 if n <= 1000 else 100
    events = Conference.objects.bulk_create([
        Conference(name=f"Synthetic event {i:03}", start_date=date(2026, 1, 1) + timedelta(days=i),
                   end_date=date(2026, 1, 2) + timedelta(days=i))
        for i in range(count)])
    through = Conference.requirements.through
    through.objects.bulk_create([through(conference_id=event.pk, asset_id=assets[(i * 10 + k) % n].pk)
                                 for i, event in enumerate(events) for k in range(10)], batch_size=250)
    return {"assets": n, "supplier_companies": 20, "users": len(tokens), "events": count,
            "requirements_links": count * 10, "own_assets": n * 3 // 5,
            "supplier_id": suppliers[0].pk, "asset_id": assets[0].pk,
            "asset_sku": assets[0].sku, "event_id": events[0].pk}, tokens


def enrich(fixture):
    from django.contrib.auth.models import User
    from core.models import (Asset, Conference, Employee, TruckChallan, QuantityAllocation,
                             ConsumableAllocation, ChallanDocument, ChallanLine, TruckManifest,
                             TruckManifestEntry, MovementReceipt, PhysicalMovement, QuantityMovement,
                             SubrentalCompany)
    actor = User.objects.get(username='perf-user-00')
    employee = Employee.objects.get(user=actor)
    owner = SubrentalCompany.objects.get(pk=fixture['supplier_id'])
    items = list(Asset.objects.order_by('pk')[:fixture['events'] * 4])
    when = datetime(2026, 1, 1, 8, tzinfo=timezone.utc)
    for index, event in enumerate(Conference.objects.order_by('pk')):
        physical, bulk, consumable, legacy = items[index * 4:index * 4 + 4]
        Asset.objects.filter(pk=bulk.pk).update(quantity=30, quantity_tracking=True, subrental_company=owner)
        Asset.objects.filter(pk__in=[consumable.pk, legacy.pk]).update(type='Consumables', quantity=100)
        Conference.objects.filter(pk=event.pk).update(consumable_data={str(legacy.pk): {'requested': 2}})
        event.assigned_employees.add(employee)
        event.staged_assets.add(physical)
        event.challan_assets.add(physical, bulk)
        first = TruckChallan.objects.create(conference=event, truck_number=1)
        second = TruckChallan.objects.create(conference=event, truck_number=2, asset_quantities={str(bulk.pk): 5})
        TruckChallan.objects.filter(pk__in=[first.pk, second.pk]).update(created_at=when)
        first.assets.add(physical)
        second.assets.add(bulk)
        allocation = QuantityAllocation.objects.create(conference=event, asset=bulk, dispatched=5, dispatched_total=5)
        ConsumableAllocation.objects.create(conference=event, asset=consumable, requested=3, state='dispatched')
        origin = {'kind': 'warehouse', 'name': 'Synthetic Warehouse', 'address': 'Synthetic address', 'conference_id': None}
        receipt = MovementReceipt.objects.create(actor=actor,
            request_id=uuid5(NAMESPACE_URL, f'tt-perf-receipt-{index}'), payload_hash='c'*64)
        physical_move = PhysicalMovement.objects.create(conference=event, asset=physical, receipt=receipt,
                                           action='dispatch', snapshot={'dispatch_origin': origin})
        PhysicalMovement.objects.filter(pk=physical_move.pk).update(created_at=when)
        quantity_move = QuantityMovement.objects.create(allocation=allocation, receipt=receipt,
            action='dispatch', quantity=5, before={}, after={}, context={'dispatch_origin': origin})
        QuantityMovement.objects.filter(pk=quantity_move.pk).update(created_at=when)
        master = ChallanDocument.objects.create(id=uuid5(NAMESPACE_URL, f'tt-perf-doc-{index}'),
             conference=event, scope='master', number=f'SYN-{index}', header={'synthetic': True})
        line = ChallanLine.objects.create(id=uuid5(NAMESPACE_URL, f'tt-perf-line-{index}'),
             document=master, asset=bulk, source_kind='supplier', supplier=owner, snapshot={'sku': bulk.sku},
             quantity=5, unit_value='10.00', position=1)
        manifest = TruckManifest.objects.create(conference=event, master=master)
        TruckManifestEntry.objects.create(manifest=manifest, master_line=line, truck=second, quantity=5,
             document_line_id=uuid5(NAMESPACE_URL, f'tt-perf-truck-line-{index}'))


def make_fixture():
    from core.models import Asset
    fixture, tokens = seed(10000)
    enrich(fixture)
    # Enrichment changes a few owners; derive rather than guess counts.
    fixture['own_assets'] = Asset.objects.filter(subrental_company__isnull=True).count()
    first = Asset.objects.order_by('pk').first()
    fixture['asset_id'] = first.pk
    fixture['asset_sku'] = first.sku
    return fixture, tokens
