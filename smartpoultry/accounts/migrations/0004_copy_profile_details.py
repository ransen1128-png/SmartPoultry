from django.db import migrations


def copy_profiles(apps, schema_editor):
    account = apps.get_model('accounts', 'UserProfile')
    details = apps.get_model('accounts', 'AccountDetails')
    db = schema_editor.connection.alias
    profiles = []
    for row in account.objects.using(db).values('first_name', 'last_name', 'phone', 'farm_id', 'id').iterator():
        profiles.append(details(account_id=row.pop('id'), **row))
        if len(profiles) == 1000:
            details.objects.using(db).bulk_create(profiles)
            profiles.clear()
    details.objects.using(db).bulk_create(profiles)


def restore_profiles(apps, schema_editor):
    account = apps.get_model('accounts', 'UserProfile')
    details = apps.get_model('accounts', 'AccountDetails')
    db = schema_editor.connection.alias
    for row in details.objects.using(db).values('account_id', 'first_name', 'last_name', 'phone', 'farm_id').iterator():
        account.objects.using(db).filter(pk=row.pop('account_id')).update(**row)


class Migration(migrations.Migration):
    dependencies = [('accounts', '0003_accountdetails_and_email_verification')]
    operations = [migrations.RunPython(copy_profiles, restore_profiles)]
