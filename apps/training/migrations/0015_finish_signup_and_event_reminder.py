from django.db import migrations

OLD = '- **Where:** Settings → Automations lists everything the app sends on its own, whether it\'s on, and links to change it. App sign-ins stay in Settings → Connections.\n- **After an online sign-up:** the thank-you email goes right away, with their link to set up their account and our Facebook page. Edit it and turn it on in Settings → Automations → Thank-you email (also from the sign-up form page).\n- **After an event:** at 10 AM the next morning, everyone who checked in gets a thank-you email naming the event, with their account link. Settings → Automations → After-event email. It\'s never sent more than 3 days late.\n- **Account reminders:** if they haven\'t set up their account, a reminder goes on day 3 and day 7 after the link was sent.\n- **News by email:** people who said yes are kept in Mailchimp automatically. Write and send news emails in Mailchimp.\n- **News by text:** people who said yes are kept in the EZ Texting group "Built to Work news". Write and send the text in EZ Texting to that group.\n- **Stay-in-touch email:** a one-time email asking past participants if they want news. Settings → Automations → Stay-in-touch email. Each address is asked once; it can be sent again later to people added since.\n- **One-to-one texts and emails:** recruiters can always text or email someone from their page, whatever they chose about news. The only block is a phone that replied STOP, until it replies START.'


def update(apps, schema_editor):
    from apps.training.handbook_content import HANDBOOK
    Section = apps.get_model("training", "HandbookSection")
    row = Section.objects.filter(slug="automatic-emails").first()
    if row and row.body.strip() == OLD.strip():  # only if nobody has edited it
        row.body = next(d["body"] for d in HANDBOOK if d["slug"] == "automatic-emails")
        row.save(update_fields=["body", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("training", "0014_automations_area")]
    operations = [migrations.RunPython(update, migrations.RunPython.noop)]
