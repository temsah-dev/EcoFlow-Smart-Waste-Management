from django.db import migrations


def mark_legacy_zero_readings(apps, schema_editor):
    SensorReading = apps.get_model("hardware", "SensorReading")
    SensorReading.objects.filter(
        paper_fill=0,
        plastic_fill=0,
        metal_fill=0,
        other_fill__isnull=True,
    ).update(
        is_legacy_unreliable=True,
        paper_status="legacy_unreliable",
        plastic_status="legacy_unreliable",
        metal_status="legacy_unreliable",
        other_status="legacy_unreliable",
    )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("hardware", "0002_systemsettings_sensorreading_is_demo_and_more"),
    ]

    operations = [
        migrations.RunPython(mark_legacy_zero_readings, noop_reverse),
    ]
