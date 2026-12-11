# Daily Task Projects

This repository contains the following daily task projects:

| Day | Project | Location |
| --- | --- | --- |
| 2 | REST API design | [day-2-rest-api-design/](day-2-rest-api-design/) |
| 3 | MongoDB fitness schema | [day-3-mongodb-fitness/](day-3-mongodb-fitness/) |
| 6 | IoT Energy Dashboard | [day-6-iot-energy-dashboard/](day-6-iot-energy-dashboard/) |
| 7 | Digital wallet and CI | [day-7-digital-wallet-ci/](day-7-digital-wallet-ci/) |
| 8 | Restaurant reservations | [day-8-restaurant-reservations/](day-8-restaurant-reservations/) |
| 9 | Finance HTTP debugging | [day-9-finance-http-debugging/](day-9-finance-http-debugging/) |
| 10 | Travel itinerary testing strategy | [day-10-travel-itinerary/](day-10-travel-itinerary/) |
| 11 | Redis caching for IoT sensor readings | [day-11-redis-caching/](day-11-redis-caching/) |
| 13 | Realtime finance budget alerts | [day-13-realtime-events/](day-13-realtime-events/) |
| 15 | System design for the IoT energy dashboard | [day-15-iot-system-design/](day-15-iot-system-design/) |
| 16 | Queue and background jobs for digital wallet payments | [day-16-digital-wallet-jobs/](day-16-digital-wallet-jobs/) |

Each listed day has a dedicated project folder containing its files and documentation.

Day 11 extends the Day-6 IoT dashboard with Redis caching for `GET /readings`; its implementation lives in the Day-6 app.
Day 13 extends the Day-9 finance tracker with an authenticated, replayable SSE event stream; its implementation lives in the Day-9 app.

## Day 10 test command

Run the travel itinerary unit and integration tests from the repository root:

```powershell
python -m unittest discover -s day-10-travel-itinerary/tests -t day-10-travel-itinerary -p "test*.py"
```
