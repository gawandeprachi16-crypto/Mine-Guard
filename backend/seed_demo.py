"""
OPTIONAL demo/development data - run this only if you want something to look
at before real field data exists (e.g. for a hackathon demo or local UI
testing).

This is intentionally a separate script from seed.py. seed.py creates the
mines + login accounts every deployment needs to function at all; this script
adds illustrative spatial hierarchy, sample compliance requirements, a sample
contractor and a week of production figures - all clearly synthetic and safe
to skip or delete in a real deployment (`flask shell` -> drop the relevant
rows, or just don't run this script against production).

Seeds all three mines (not just Mine A) so multi-mine scoping, the mine
selector UI, and cross-mine data isolation actually have something to show/
test against instead of Mine B/C sitting empty.

Usage:  python3 -m backend.seed_demo
"""
from datetime import datetime, timedelta
from .app import create_app
from .models import db, Mine, Zone, Location, ComplianceRequirement, Contractor, ProductionRecord


def seed_demo():
    app = create_app()

    with app.app_context():
        mines = Mine.query.order_by(Mine.id).all()
        if not mines:
            print("Run `python3 -m backend.seed` first - no mines exist yet.")
            raise SystemExit(1)

        for i, mine in enumerate(mines):
            if not Zone.query.filter_by(mine_id=mine.id).first():
                north = Zone(mine_id=mine.id, name="North Zone", zone_type="surface")
                processing = Zone(mine_id=mine.id, name="Processing Zone", zone_type="processing")
                db.session.add_all([north, processing])
                db.session.flush()

                sec3 = Location(mine_id=mine.id, zone_id=north.id, name="Section 3", location_type="section", map_x=28, map_y=35)
                workshop = Location(mine_id=mine.id, zone_id=processing.id, name="Workshop", location_type="facility", map_x=62, map_y=55)
                db.session.add_all([sec3, workshop])
                db.session.flush()

                excavator = Location(mine_id=mine.id, zone_id=north.id, parent_location_id=sec3.id, name="Excavator E-01", location_type="equipment", map_x=32, map_y=40)
                db.session.add(excavator)
                print(f"Seeded demo spatial hierarchy for {mine.name} (North Zone / Processing Zone).")

            if not ComplianceRequirement.query.filter_by(mine_id=mine.id).first():
                db.session.add(ComplianceRequirement(
                    mine_id=mine.id, title="Annual Safety Audit", category="Safety",
                    due_date=datetime.utcnow() + timedelta(days=3 + i * 5),
                ))
                db.session.add(ComplianceRequirement(
                    mine_id=mine.id, title="Environmental Clearance Renewal", category="Environmental",
                    due_date=datetime.utcnow() + timedelta(days=20 + i * 5),
                ))
                print(f"Seeded demo compliance requirements for {mine.name}.")

            if not Contractor.query.filter_by(mine_id=mine.id).first():
                db.session.add(Contractor(
                    company_name=f"ABC Mining Services ({mine.name})", contract_code=f"CT-{100 + i}", mine_id=mine.id,
                    work_type="Equipment Maintenance", start_date=datetime.utcnow().date(),
                    end_date=(datetime.utcnow() + timedelta(days=180)).date(),
                    compliance_status="Compliant", safety_training_verified=True,
                    documents_total=8, documents_verified=8,
                ))
                print(f"Seeded demo contractor for {mine.name}.")

            if not ProductionRecord.query.filter_by(mine_id=mine.id).first():
                today = datetime.utcnow().date()
                for n in range(7, -1, -1):
                    d = today - timedelta(days=n)
                    db.session.add(ProductionRecord(mine_id=mine.id, date=d, target_tonnes=5000 - i * 300, actual_tonnes=4600 - i * 300 + (n * 37) % 500))
                print(f"Seeded 8 days of demo production records for {mine.name}.")

        db.session.commit()
        print("\nDemo data seed complete. This data is illustrative only.")


if __name__ == "__main__":
    seed_demo()
