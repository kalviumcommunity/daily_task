# Day 2 — REST API Design: Course Project Portfolio

A small API for publishing course-project showcases and collecting peer feedback. It implements exactly four endpoints and uses only the Python standard library.

## Run and test

Requires Python 3.11+.

```powershell
cd day-2-rest-api-design
python -m app.server
```

The API listens at `http://127.0.0.1:8081` by default. Override the host and port with `PORTFOLIO_HOST` and `PORTFOLIO_PORT`. In another PowerShell window, run:

```powershell
python -m unittest discover -s tests -v
```

You can also replay the HTTP requests in `evidence/curl-session.txt` with curl (the examples use the same local base URL). Data is held in memory and resets when the server restarts.

## API contract

All request bodies must be JSON objects sent with `Content-Type: application/json`. Timestamps are ISO 8601 UTC strings. Every error uses this shape:

```json
{
  "error": {
    "code": "validation_error",
    "message": "rating must be an integer from 1 to 5."
  }
}
```

| Method and path | Request JSON | Success response and status | Validation and errors |
| --- | --- | --- | --- |
| `POST /api/projects` | `{"title":"Campus Garden","description":"A student-led community garden.","owner":"Vishwajeet","repo_url":"https://example.com/campus-garden"}` (`repo_url` optional) | `201 Created`; project object containing `id`, `title`, `description`, `owner`, `repo_url`, `created_at` | `title` 1–100 chars, `description` 1–2000, `owner` 1–100; optional `repo_url` must be an HTTP(S) URL. Invalid fields: `400`; wrong media type: `415`; oversized body: `413`. |
| `GET /api/projects` | None | `200 OK`; `{"data":[project,...],"count":1}` | No filters or pagination in this first version. |
| `POST /api/projects/{project_id}/feedback` | `{"author_name":"Aarav","rating":5,"comment":"Clear goals and an impressive community impact."}` | `201 Created`; feedback object containing `id`, `project_id`, `author_name`, `rating`, `comment`, `created_at` | Project must exist (`404`); author 1–100 chars, rating integer 1–5, comment 1–1000 chars. Invalid fields: `400`; wrong media type: `415`; oversized body: `413`. |
| `GET /api/projects/{project_id}/feedback` | None | `200 OK`; `{"data":[feedback,...],"count":1}` | Unknown project: `404`. |

Unknown routes return `404 Not Found`. `GET` collection responses return an empty array and `count: 0` when no projects or feedback exist.

## Assumptions

- Each project is a public portfolio showcase. Authentication, authorization, moderation, and user accounts are outside this Day 2 prototype.
- A feedback entry is a single peer review for a specific project; the API does not enforce one review per person because there is no authenticated identity.
- The service is a design/demo exercise, so data is in-memory rather than persisted. Restarting the process clears projects and feedback.
- Project IDs and feedback IDs are generated UUIDs. Rating is an integer from one to five stars.

## Failure case

Posting feedback for a project ID that does not exist returns `404 Not Found` and `{"error":{"code":"project_not_found","message":"Project was not found."}}`. Invalid values such as a `rating` outside 1–5 return `400 Bad Request` with the shared error envelope; no record is created.

## How it was tested

The unit/integration suite starts the HTTP server on an ephemeral local port and exercises the four routes, project creation/listing, feedback creation/listing, invalid input, and unknown-project handling. A live curl run against the server is recorded in [`evidence/curl-session.txt`](evidence/curl-session.txt); it includes a successful create/list/feedback workflow and a failure response.
