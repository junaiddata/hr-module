import hmac
import json
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import Attendance, AttendancePunch, Employee
from .views import _approved_leave_today

MIN_GAP = timedelta(minutes=5)   # closer punches count as one
OUT_CODES = {1, 2}
LATE_HOUR = 15                   # a single punch from 3 PM is treated as OUT


def _machine_times(punches):
    """(check_in, check_out) from one day's punches, oldest first."""
    first = timezone.localtime(punches[0].punched_at)
    last = timezone.localtime(punches[-1].punched_at)
    if last - first > MIN_GAP:
        return first.time(), last.time()
    if punches[0].punch_code in OUT_CODES or first.hour >= LATE_HOUR:
        return None, last.time()
    return first.time(), None


def _rebuild_day(employee, day):
    start = timezone.make_aware(datetime.combine(day, time.min))
    punches = list(AttendancePunch.objects.filter(
        machine_id=employee.machine_id,
        punched_at__gte=start,
        punched_at__lt=start + timedelta(days=1),
    ).order_by('punched_at'))
    if not punches:
        return

    machine_in, machine_out = _machine_times(punches)
    record = Attendance.objects.filter(employee=employee, date=day).first()

    if record is None:
        if _approved_leave_today(employee, day):
            return
        Attendance.objects.create(
            employee=employee, date=day, status='present',
            check_in=machine_in, check_out=machine_out, source='device',
        )
        return

    # Existing record: never change status or source, only widen the times
    ins = [t for t in (record.check_in, machine_in) if t]
    outs = [t for t in (record.check_out, machine_out) if t]
    new_in = min(ins) if ins else None
    new_out = max(outs) if outs else None
    if (new_in, new_out) != (record.check_in, record.check_out):
        record.check_in, record.check_out = new_in, new_out
        record.save(update_fields=['check_in', 'check_out', 'updated_at'])


@csrf_exempt
@require_POST
def punch_sync(request):
    key = settings.PUNCH_SYNC_KEY
    sent = request.headers.get('X-Sync-Key', '')
    if not key or not hmac.compare_digest(sent.encode(), key.encode()):
        return JsonResponse({'status': 'error', 'message': 'Unauthorized'}, status=403)

    try:
        rows = json.loads(request.body)['punches']
        parsed = [
            (
                str(r['user_id']).strip(),
                timezone.make_aware(datetime.strptime(r['timestamp'], '%Y-%m-%d %H:%M:%S')),
                r.get('punch'),
            )
            for r in rows
        ]
    except (KeyError, ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid data'}, status=400)

    start_date = date.fromisoformat(settings.PUNCH_SYNC_START_DATE)
    new_count = 0
    days = set()
    for machine_id, punched_at, code in parsed:
        day = timezone.localtime(punched_at).date()
        if day < start_date:
            continue
        _, created = AttendancePunch.objects.get_or_create(
            machine_id=machine_id, punched_at=punched_at,
            defaults={'punch_code': code},
        )
        new_count += created
        days.add((machine_id, day))

    employees = {
        e.machine_id: e
        for e in Employee.objects.filter(
            machine_id__in={m for m, _ in days}, is_active=True
        )
    }
    for machine_id, day in days:
        if machine_id in employees:
            _rebuild_day(employees[machine_id], day)

    return JsonResponse({
        'status': 'success',
        'received': len(parsed),
        'new': new_count,
        'unmatched_ids': sorted({m for m, _ in days} - set(employees)),
    })







