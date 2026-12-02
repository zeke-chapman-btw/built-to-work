"""Add Instagram beside Facebook in the saved thank-you emails, with both as links."""
from django.db import migrations

FB = "https://www.facebook.com/BuiltToWorkUSA/"
IG = "https://www.instagram.com/builttoworkusa/"
BOTH = f"[Facebook]({FB}) and [Instagram]({IG})"


def add_instagram(body):
    if "instagram" in body.lower():
        return body
    if f"[Facebook]({FB})" in body:
        return body.replace(f"[Facebook]({FB})", BOTH, 1)
    for plain in ("on Facebook", "on facebook"):
        if plain in body:
            return body.replace(plain, "on " + BOTH, 1)
    return body


def forwards(apps, schema_editor):
    ConnectionSetting = apps.get_model("messaging", "ConnectionSetting")
    for row in ConnectionSetting.objects.filter(key__in=["signup_thanks", "event_thanks"]):
        values = dict(row.values or {})
        body = values.get("body")
        if isinstance(body, str):
            new = add_instagram(body.replace("\r\n", "\n"))
            if new != body:
                values["body"] = new
                row.values = values
                row.save(update_fields=["values"])


class Migration(migrations.Migration):
    dependencies = [("messaging", "0018_finish_signup_event_reminder")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
