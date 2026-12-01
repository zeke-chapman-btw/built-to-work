from django.db import migrations

OLD_AUTOMATIC = '- **After an online sign-up:** the thank-you email goes right away, with their link to set up their account and our Facebook page. Turn it on and edit it in Settings → Connections → Thank-you email (also from the sign-up form page).\n- **After an event:** at 10 AM the next morning, everyone who checked in gets a thank-you email naming the event, with their account link. Settings → Connections → After-event email. It\'s never sent more than 3 days late.\n- **Account reminders:** if they haven\'t set up their account, a reminder goes on day 3 and day 7 after the link was sent.\n- **News by email:** people who said yes are kept in Mailchimp automatically. Write and send news emails in Mailchimp.\n- **News by text:** people who said yes are kept in the EZ Texting group "Built to Work news". Write and send the text in EZ Texting to that group.\n- **Stay-in-touch email:** a one-time email asking past participants if they want news. Settings → Connections → Stay-in-touch email. Each address is asked once; it can be sent again later to people added since.\n- **One-to-one texts and emails:** recruiters can always text or email someone from their page, whatever they chose about news. The only block is a phone that replied STOP, until it replies START.'
OLD_ADMIN_END = "- **Connections:** Stripe (billing), Mailchimp (marketing), email and text. Keys are entered on the app's Connections page, never shared in chat."


def update(apps, schema_editor):
    from apps.training.handbook_content import HANDBOOK
    Section = apps.get_model("training", "HandbookSection")
    new = {d["slug"]: d["body"] for d in HANDBOOK}
    row = Section.objects.filter(slug="automatic-emails").first()
    if row and row.body.strip() == OLD_AUTOMATIC.strip():  # only if nobody has edited it
        row.body = new["automatic-emails"]
        row.save(update_fields=["body", "updated_at"])
    row = Section.objects.filter(slug="admin-setup").first()
    if row and row.body.rstrip().endswith(OLD_ADMIN_END):
        row.body = new["admin-setup"]
        row.save(update_fields=["body", "updated_at"])


class Migration(migrations.Migration):
    dependencies = [("training", "0013_participant_side_account_link")]
    operations = [migrations.RunPython(update, migrations.RunPython.noop)]
