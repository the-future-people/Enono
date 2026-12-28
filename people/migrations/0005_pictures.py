from django.db import migrations

PICTURES = ["pineapple", "pepper", "fish", "tomato", "corn", "egg", "plantain", "sobolo"]


def give_everyone_a_picture(apps, schema_editor):
    """In turn, so the first eight people at a branch each get their own."""
    given = {}
    for user in apps.get_model("people", "User").objects.filter(picture="").order_by("pk"):
        place = given.get(user.branch_id, 0)
        user.picture = PICTURES[place % len(PICTURES)]
        user.save(update_fields=["picture"])
        given[user.branch_id] = place + 1


class Migration(migrations.Migration):
    dependencies = [("people", "0004_devices_and_pins")]

    operations = [migrations.RunPython(give_everyone_a_picture, migrations.RunPython.noop)]
