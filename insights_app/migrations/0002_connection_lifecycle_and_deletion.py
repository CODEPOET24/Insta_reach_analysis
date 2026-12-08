from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('insights_app', '0001_instagramconnection'),
    ]

    operations = [
        migrations.AddField(
            model_name='instagramconnection',
            name='last_sync_error',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='instagramconnection',
            name='last_webhook_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='instagramconnection',
            name='sync_requested_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='instagramconnection',
            name='sync_started_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name='instagramconnection',
            index=models.Index(fields=['sync_requested_at'], name='insights_ap_sync_reque_8f4b72_idx'),
        ),
        migrations.AddIndex(
            model_name='instagramconnection',
            index=models.Index(fields=['is_active', 'last_sync_at'], name='insights_ap_is_activ_1d7d17_idx'),
        ),
        migrations.CreateModel(
            name='DataDeletionRequest',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('confirmation_code', models.CharField(max_length=80, unique=True)),
                ('status', models.CharField(choices=[('completed', 'Completed'), ('failed', 'Failed')], default='completed', max_length=20)),
                ('requested_at', models.DateTimeField(auto_now_add=True)),
                ('completed_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'indexes': [models.Index(fields=['requested_at'], name='insights_ap_requeste_0f7aab_idx')],
            },
        ),
    ]
