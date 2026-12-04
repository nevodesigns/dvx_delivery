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
- **Set my location**: the customer taps where they are on the robot's live map. The app
  tells them if the spot is open floor, an object (the robot stops beside it) or not mapped
  yet (the robot explores its way there).
- Live tracking: the robot moving on the map, its planned path, time and distance left,
  and the order's steps.
- A 4-digit code: the customer types it when the robot arrives to receive the order.

**Team control page**
- **STOP / RESUME**: stops the robot at once and pauses deliveries (space bar works too).
- **Start mapping + navigation**: runs the robot's SLAM and Nav2 launch from a button.
- Health lights: lidar, wheels, map, position on the map, Nav2.
- On-screen joystick (and arrow keys / W A S D) for driving by hand.
- Set home here, set store here, send home, save map.
- Tap the map and send the robot there (test goal).
- Orders: open or close, express or store pickup mode, mark delivered, cancel.
- The customer link with a QR code.

**Store screen**: shows when the robot is waiting at the store, with a big
"Loaded, send DVX" button (store pickup mode only).

## How the robot reaches a spot it has never seen

Nav2 refuses a goal outside the map built so far. So while the customer's pin is outside
the map, the app sends the robot to the edge of the map in the pin's direction. As it
drives, the lidar sees further and the map grows. Every 2 seconds the app checks again;
once the pin is inside the map, the robot is sent to the pin itself. Nav2 plans through
unknown (grey) space by default, so it also heads into unexplored parts of the map and
replans as obstacles appear.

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

## Event day checklist

1. Bring your own Wi-Fi (a phone hotspot or a small router). Put the Pi, the laptop and
   the customers' phones on it.
2. Charge the battery fully. The app cannot read the battery, so watch the robot.
3. Mark the start spot on the floor with tape. That spot becomes Home.
4. Start the robot, open the team page, press **Start mapping + navigation**.
5. Optional: drive one slow lap with the joystick so the map is clearer for customers.
6. Change the team PIN (`team_pin` in your settings file).
7. Show the QR code. Judges order on their own phones and drop a pin where they sit.
8. Keep a finger near **STOP**.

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
