# Day 12 — Restaurant Reservation Security

## Setup

Requires Python 3.11+. From the repository root in PowerShell:

```powershell
cd day-8-restaurant-reservations
$env:RESERVATION_ADMIN_TOKEN = [guid]::NewGuid().ToString("N")
python -m app.server
```

Keep the generated token private. Reservation listing and cancellation require
`Authorization: Bearer <token>`; they return `503` when no token is configured
and `401` when a configured token is missing or incorrect. Booking and
availability remain public. Run tests from the repository root:

```powershell
python -m unittest discover -s day-8-restaurant-reservations\tests -t day-8-restaurant-reservations -v
```

## Threat model

**Assets**

1. Guest names and reservation IDs.
2. Reservation date, time, party size, and table assignments.
3. Availability and reservation status.
4. Cancellation outcomes and fees.
5. Reservation JSON data and the admin credential.

**Threats and mitigations**

1. **Reservation enumeration or unauthorized cancellation:** Protect listing
   and cancellation with a bearer token; compare tokens in constant time.
2. **Malformed input or injection:** Validate party size, date, and slot;
   persist JSON rather than constructing database queries. No injection sink
   was identified in the reviewed service.
3. **Exposure through deployment or credential handling:** Keep the service
   bound to loopback by default, do not commit the admin token, restrict access
   to the data file, and use HTTPS plus a secret manager when deployed remotely.

## Decisions and review

- The reservation list contains guest PII, and reservation IDs are not
  authorization. Both listing and cancellation now require the same configured
  admin token; absent configuration fails closed without disabling public
  availability or booking.
- No hardcoded credential was found. The token is read from
  `RESERVATION_ADMIN_TOKEN` and is not included in health responses or logs.
- The HTTP surface uses validated values and JSON file storage; no SQL or shell
  interpolation was found.
