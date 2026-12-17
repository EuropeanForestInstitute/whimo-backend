from django.db import migrations


def register_send_daily_reports_task(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")

    crontab, _ = CrontabSchedule.objects.get_or_create(
        minute="0",
        hour="18",
        day_of_month="*",
        month_of_year="*",
        day_of_week="*",
    )

    PeriodicTask.objects.get_or_create(
        name="Send daily reports",
        task="whimo.contrib.tasks.reports.send_daily_reports",
        crontab=crontab,
    )


def remove_send_daily_reports_task(apps, schema_editor) -> None:
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(task="whimo.contrib.tasks.reports.send_daily_reports").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0037_add_daily_report"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(
            code=register_send_daily_reports_task,
            reverse_code=remove_send_daily_reports_task,
        ),
    ]
