from django.db import migrations, models

HELP = "Recruiters can always edit the people assigned to them. When on, they can edit every participant."


def edit_field(model=None):
    field = models.BooleanField(default=False, db_default=False, help_text=HELP)
    field.set_attributes_from_name("edit_all_participants")
    if model is not None:
        field.model = model
    return field


def add_setting(apps, schema_editor):
    profile = apps.get_model("staffing", "StaffProfile")
    if schema_editor.connection.vendor == "sqlite":
        # Native ADD COLUMN; rebuilding StaffProfile would break the identity guard triggers (see 0003).
        q = schema_editor.quote_name
        schema_editor.execute(f"ALTER TABLE {q(profile._meta.db_table)} ADD COLUMN {q('edit_all_participants')} bool NOT NULL DEFAULT 0")
    else:
        schema_editor.add_field(profile, edit_field(profile))


def remove_setting(apps, schema_editor):
    profile = apps.get_model("staffing", "StaffProfile")
    if schema_editor.connection.vendor == "sqlite":
        q = schema_editor.quote_name
        schema_editor.execute(f"ALTER TABLE {q(profile._meta.db_table)} DROP COLUMN {q('edit_all_participants')}")
    else:
        schema_editor.remove_field(profile, edit_field(profile))


class Migration(migrations.Migration):
    dependencies = [("staffing", "0005_fill_user_names")]
    operations = [migrations.SeparateDatabaseAndState(
        database_operations=[migrations.RunPython(add_setting, remove_setting)],
        state_operations=[migrations.AddField(model_name="staffprofile", name="edit_all_participants", field=edit_field())],
    )]
