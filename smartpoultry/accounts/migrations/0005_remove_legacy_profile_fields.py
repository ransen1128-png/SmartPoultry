from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('accounts', '0004_copy_profile_details')]

    operations = [
        migrations.RemoveField(
            model_name='userprofile',
            name='farm',
        ),
        migrations.RemoveField(
            model_name='userprofile',
            name='first_name',
        ),
        migrations.RemoveField(
            model_name='userprofile',
            name='last_name',
        ),
        migrations.RemoveField(
            model_name='userprofile',
            name='phone',
        ),
    ]
