# DVX Delivery

A delivery app for a ROS 2 robot. Customers open it on their phones, order from demo
stores, pick **DVX Robot** as the delivery method and drop a pin where they are on the
robot's live map. The robot drives there with Nav2, mapping as it goes, even into areas it
has not seen yet. The stores are made up; the robot part is real.

Built for the DVX delivery UGV (ROS 2 Jazzy, Nav2, slam_toolbox, Camsense X1 lidar), but it
works with any robot that runs SLAM and Nav2. It runs on **Humble, Jazzy and Lyrical**.

| Page | Who | Address |
|---|---|---|
| Customer app | anyone with a phone on the same Wi-Fi | `http://<laptop IP>:8000/` |
| Team control | the team (PIN) | `http://<laptop IP>:8000/team` |
| Store screen | whoever loads the robot (PIN) | `http://<laptop IP>:8000/store` |

## What it does

**Customer app**
- Demo stores with menus, search and categories; a basket.
- Checkout with **DVX Robot** as the default delivery method. The motorbike rider is shown
  but disabled (not allowed past the gate).
- **Scan the code on your table**: the team prints a QR code for each table or area. A
  customer who scans it opens the app with that spot already set as the delivery point,
  so nobody has to find themselves on a map.
- **Pick your table or area** from a list of named spots, when there is no code to scan.
- **Set my location** on the robot's live map, as a fallback. "Turn map to DVX's view"
  rotates the map so up is the way the robot faces, which makes it easier to read
  against the room. The app tells them if the spot is open floor, an object (the robot
  stops beside it) or not mapped yet (the robot explores its way there).
- Live tracking: the robot moving on the map, its planned path, time and distance left,
  and the order's steps.
- A 4-digit code: the customer types it when the robot arrives to receive the order.

**Team control page** (links to the gate screen, security desk and store screen)
- **STOP / RESUME**: stops the robot at once and pauses deliveries (space bar works too).
- **Start mapping + navigation**: runs the robot's SLAM and Nav2 launch from a button.
- Health lights: lidar, wheels, map, position on the map, Nav2.
- On-screen joystick (and arrow keys / W A S D) for driving by hand.
- Set home here, set store here, send home, save map.
- Tap the map and send the robot there (test goal).
- Orders: open or close, express or store pickup mode, mark delivered, cancel.
- **Send to tapped point**: if a customer's pin is wrong, tap where they really are and
  move their order there, even while the robot is driving.
- **Spots (table codes)**: name a place and save it at the robot's position or at a
  tapped point. "Print QR codes" opens a sheet with one code per spot.
- The customer link with a QR code.

**Store screen**: shows when the robot is waiting at the store, with a big
"Loaded, send DVX" button (store pickup mode only).

## Gate, partners, shifts and the security desk

**Gate screen (`/gate`)**, for the security post or base station (team PIN):
- Riders hand in parcels at the gate. The guard types who it is for and picks the spot; DVX
  gets an order, and the screen shows the unlock code, a tracking link, a QR code and a
  "Send on WhatsApp" button for the recipient.
- When DVX is waiting at the base station (Home), "Loaded, send DVX" sends it off. The
  guard's name goes into the order's log.

**Partner orders** (shops and delivery apps): add each partner with a long random key under
`partners` in your settings, then:

```bash
curl -X POST http://<laptop>:8000/api/partner/orders -H "X-Partner-Key: <key>" \
  -H "Content-Type: application/json" \
  -d '{"ref": "A-123", "customer_name": "Tolu", "items": [{"name": "Jollof rice", "qty": 2}], "drop": {"spot": "Hostel B"}}'
# -> {"ok": true, "order": {"id", "code", "status", "track_url"}}
curl http://<laptop>:8000/api/partner/orders/<id> -H "X-Partner-Key: <key>"   # status and log
```

The parcel is handed over at the gate (mode `gate`), so partner riders never pass it.

**Day and night shift** (team page): at night only on-campus shops take orders
(`"on_campus": true` in the stores file) and the gate is closed. `auto` follows the clock
(`orders.night_start` / `night_end`).

**Security desk (`/desk`)**: live map, a big STOP (space bar too), battery, cargo bay lock,
and every order of the day with its chain of custody: who placed it, who loaded it, each
wrong code, who opened it, who changed or canceled it, with times. "Download log" saves it as
CSV.

**Battery and cargo lock** (optional, for robots that have them): `ros.battery_topic`
(sensor_msgs/BatteryState) shows the battery and stops new orders below `battery.low_v`;
`ros.cargo_lock_service` (std_srvs/SetBool, true = lock) locks the bay when loaded and unlocks
it when the right code is typed. The simulated robot has both.

## How the robot reaches a spot it has never seen

Nav2 refuses a goal outside the map built so far. So while the customer's pin is outside
the map, the app sends the robot to the edge of the map in the pin's direction. As it
drives, the lidar sees further and the map grows. Every 2 seconds the app checks again;
once the pin is inside the map, the robot is sent to the pin itself. Nav2 plans through
unknown (grey) space by default, so it also heads into unexplored parts of the map and
replans as obstacles appear. While exploring, the edge point is moved onto floor the
robot has already seen, at least 0.6 m from obstacles, so it does not aim into rows of
chairs it cannot see past.

A pin on a solid table or counter is moved to floor the lidar has actually seen beside
it (the inside of a table is never seen, only its outline).

If the robot makes no real progress for 20 seconds, it backs out along the path it came
in on and tries another way. From then on the app plans its own route that keeps 0.32 m
from everything seen, so gaps between chair legs count as closed, and leads Nav2 along
it with waypoints 2 m apart. This works whatever Nav2's own tuning is. Stalling within
0.5 m of its target counts as arrived.

Tested with the real slam_toolbox and Nav2 in the NitHub-like world, no map at the start,
five orders in a row: the judges' table past the rows of chairs (128 s), a pin on the
meeting table (36 s, stopped at its edge), the kitchenette (61 s), a desk aisle (42 s)
and reception (79 s).

A pin on an obstacle (a chair, a table, the person standing there) is moved to the
nearest open floor within 1.5 m. If the exact spot cannot be reached, stopping within
1.2 m counts as arrived ("as close as it could get"). All of these distances are in the
settings.

## Delivery modes

- **Express** (default): the item is already on the robot. It drives straight to the
  customer, waits for the code, then goes home.
- **Store pickup**: set a store spot first (drive there, "Set store here"). The robot goes
  to the store, waits for "Loaded" on the store screen, then delivers.

One robot, so orders queue. Home is set automatically where the robot is when the map
first appears; "Set home here" changes it.

## Why there is no "use my current location" button

A phone does not know where it is inside a building: GPS is 5 to 20 m off indoors and
the robot's map has its own coordinates that the phone knows nothing about. So the app
uses things that are certain instead: a QR code on the table (one scan, exact), a named
spot from a list, or a pin on the robot's own map. The team can move any order to the
right place from the team page.

## Install

Needs ROS 2 (Humble, Jazzy or Lyrical) with `nav2_msgs`. Nothing else: the web server is
Python's own, so there is no pip or npm step. For the QR code on the team page, install
`python3-qrcode` (optional).

```bash
cd ~/dvx_ugv_ws/src
git clone <this repo> dvx_delivery
cd ~/dvx_ugv_ws
colcon build --packages-select dvx_delivery
source install/setup.bash
```

## Run

**Try it without a robot** (no ROS needed, a simulated robot in a made-up hall):

```bash
python3 -m dvx_delivery --sim          # from the repo folder
ros2 run dvx_delivery server --sim     # or, after colcon build
```

**With the real robot**:

1. On the Pi: `ros2 launch dvx_ugv_bringup real_robot.launch.py` (wheels, lidar, TF).
2. On the laptop:
   ```bash
   ros2 run dvx_delivery server --config ~/dvx_ugv_ws/src/dvx_delivery/config/dvx_ugv.yaml
   ```
3. Open `http://localhost:8000/team`, enter the PIN printed in the terminal, and press
   **Start mapping + navigation**. (Or run `slam_nav.launch.py` yourself in another
   terminal; the app finds it either way.)
4. Wait for the health lights to turn green, then share the customer link or QR code.

Both machines need the same Wi-Fi and `ROS_DOMAIN_ID`, as in the robot's own README.

**Test the ROS side without hardware**: `ros2 run dvx_delivery fake_robot` starts a fake
robot that offers `/map`, TF, `/odom`, `/scan`, `/plan`, `navigate_to_pose` and `/cmd_vel`.
Add `--ros-args -p stamped:=false` to make it take plain `Twist` like a Humble robot.
Or both at once: `ros2 launch dvx_delivery dvx_delivery.launch.py fake_robot:=true`.

## Practice in a NitHub-like world

`practice.launch.py` runs the real slam_toolbox and Nav2 against a simulated robot
(`sim_robot`: lidar, wheels, TF, `/cmd_vel`) in an approximate model of the NitHub
co-working floor, then starts the app. No hardware and no Gazebo needed.

```bash
ros2 launch dvx_delivery practice.launch.py            # app on http://localhost:8000
ros2 launch dvx_delivery practice.launch.py rviz:=true  # also open RViz
ros2 launch dvx_delivery practice.launch.py world:=hall
```

The NitHub layout is a guess (entrance, reception, glass partition, desk rows, a meeting
room, rows of chairs and a judges' table); no floor plan is public. The real room will
differ, which is fine: the robot maps whatever is there.

The same worlds are in `worlds/` as Gazebo (Harmonic) SDF files. Open one with
`gz sim worlds/nithub.sdf`. Regenerate them after editing `dvx_delivery/worlds.py`:
`python3 -m dvx_delivery.worlds nithub > worlds/nithub.sdf`.

## Event day checklist

How the robot, laptop, app and phones connect, who runs what, and the start-up order:
[docs/SYSTEM.md](docs/SYSTEM.md).


For the DVX UGV: the Pi runs `real_robot.launch.py` (wheels, lidar, TF); one laptop runs
SLAM, Nav2 and this app. Workspace on the laptop: `~/dvx_ugv_ws/src` holds
`delivery-ugv` (branch `mbp-restructure`) and `dvx_delivery`. `scripts/event.sh` does the
fiddly parts.

1. **Wi-Fi.** The Pi joins the network it was flashed with by itself. Make that network:
   either this laptop (`scripts/event.sh hotspot NAME PASSWORD`, no router needed) or a
   phone hotspot with mobile data. Customers' phones join the same network.
2. **Pi clock.** With no internet the Pi (no clock battery) may have the wrong time, and
   then SLAM and Nav2 drop its data. `scripts/event.sh pi-time USER@PI` copies the
   laptop's time over. A phone hotspot with data avoids this.
3. **Robot.** Battery charged (the app cannot read it). Put the robot on a taped start
   mark, always facing the same way: the map starts there, so saved spots stay valid
   after a restart. On the Pi: `ros2 launch dvx_ugv_bringup real_robot.launch.py`.
4. **Laptop.** `scripts/event.sh check` (lidar, wheels, TF arriving?), then
   `scripts/event.sh start`. Same `ROS_DOMAIN_ID` as the Pi (default 0).
5. Open `/team` (PIN in the terminal) and press **Start mapping + navigation**. Wait for
   five green lights. Optional: one slow lap with the joystick for a cleaner map.
6. **Spots.** Drive beside each table, type its name, **Save at robot**. If there is a
   printer, **Print QR codes** and tape them down; if not, customers pick from the list.
7. Show the customer QR code from the team page. Judges order on their own phones.
8. Keep a finger near **STOP** (space bar works).

## Settings

The defaults are in `dvx_delivery/data/dvx_delivery.yaml`, with a comment on each line.
Make your own file with only what you want to change and pass it with `--config`.
`config/dvx_ugv.yaml` is the one for the DVX UGV. The main groups:

- `ros`: topic and frame names, the Nav2 action name, `cmd_vel_type` (`auto` finds out
  whether the robot listens for `Twist` or `TwistStamped`).
- `navigation`: speeds for time estimates, goal clearance, snapping, exploring, timeouts.
- `teleop`: joystick top speeds.
- `orders`: default mode, automatic home.
- `stack`: the commands the "Start" button runs, and a setup line to source first.
- `stores_file`: point it at your own JSON to change the stores and menus.

## Using it with another robot or another ROS 2 version

Everything the app uses from ROS is the same on Humble, Jazzy and Lyrical:
`nav2_msgs/action/NavigateToPose` and its feedback, `nav_msgs/OccupancyGrid`,
`nav_msgs/Path`, TF and slam_toolbox's save services. The one difference, `Twist` on
Humble and `TwistStamped` on Jazzy and later, is detected at run time. For another robot,
set its topic and frame names and its launch command in a settings file. Nothing else
should need to change.

The robot's computer and the laptop should run the same ROS 2 version if possible. ROS 2
does not promise that different versions talk to each other (a Humble laptop with a Jazzy
Pi usually works for these topics, but test it with the real robot before the event).

## How it fits together

```
Phones / laptop browser  --HTTP-->  server.py (web pages + JSON API)
                                       |
                                    orders.py  (orders, queue, STOP, home/store)
                                       |
                                  navigator.py (explore to pins outside the map, snapping)
                                       |
                    driver_ros.py (Nav2, /map, TF, /cmd_vel)  or  driver_sim.py (simulated)
```

The browser asks the server for the robot's state about once a second and fetches the map
again only when it has changed.

## Tests

```bash
python3 -m pytest test     # map helpers and the explore-to-the-pin logic, no ROS needed
```

## Known limits

- The pin is only as accurate as the tap. The 1 m grid, the robot icon and the shapes on
  the map (tables, people) help customers find their spot.
- The lidar sees one flat slice about 35 cm above the floor. It can miss table tops,
  bags or anything higher or lower, so keep the floor path clear.
- No battery reading, cargo lock, buzzer or camera on the robot yet; the code is checked
  in the app.
- Orders live in memory: restarting the app clears them.
- Phone GPS is not used: it does not work indoors and is far too coarse for this.

## License

Apache-2.0
