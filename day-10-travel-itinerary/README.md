# Day 10 - Travel itinerary testing strategy

## Setup

From the repository root, run:

```powershell
python -m unittest discover -s day-10-travel-itinerary/tests -t day-10-travel-itinerary -p "test*.py"
```

## Compact implementation note

Test the pure `ItineraryStore` rules for fast feedback, and use one real HTTP server integration test for the activity route. Fixtures create an owner-owned trip and isolate store state per test. Assertions verify both returned values and the exceptions prevented by the rules.

Business-rule edge cases:

- **Invalid interval:** rejects an activity whose end is not after its start; prevents negative or zero-length bookings.
- **Overlap:** rejects any partial or full time overlap inside one trip; prevents double-booked collaborators from overwriting the schedule.
- **Viewer permission:** rejects schedule edits by a viewer; prevents read-only collaborators from changing a saved trip.
- **API integration:** verifies `POST /api/trips/{id}/activities` accepts an editor, returns `201`, and persists the created activity.

## One demonstrated edge case

```python
store.add_activity(
    trip_id,
    "owner@example.com",
    "Breakfast",
    "2026-12-10T10:00:00",
    "2026-12-10T11:00:00",
)
# Raises ValidationError: "Activity overlaps another activity..."
```
