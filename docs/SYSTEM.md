# How DVX fits together

How the robot, the laptop, the web app and the phones connect, for the demo and for a pilot.

## The pieces

```
  Judges' and team phones              Team laptop (browser)
  (customer app, scan table QR)        (/team: STOP, map, health, joystick)
              \                              /
               \  HTTP on the Wi-Fi, port 8000
                \                          /
        +------------------------------------------+
        |  LAPTOP  (Ubuntu, ROS 2 Humble or Jazzy) |
        |  dvx_delivery app (web server + rclpy)   |
        |  slam_toolbox (builds the map live)      |
        |  Nav2 (plans and drives to a goal)       |
        +------------------------------------------+
                         |
            ROS 2 over the same Wi-Fi (DDS), ROS_DOMAIN_ID=6
            robot -> laptop: /scan, /odom, /tf, /tf_static
            laptop -> robot: /cmd_vel (TwistStamped)
                         |
        +------------------------------------------+
        |  ROBOT  Pi 3 A+ (Ubuntu 24.04, Jazzy)    |
        |  real_robot.launch.py:                   |
        |   ros2_control + diff_drive_controller   |
        |   Camsense X1 lidar driver (/scan, 6 Hz) |
        |   robot_state_publisher (TF)             |
        +------------------------------------------+
                         |  serial (MBP protocol)
        +------------------------------------------+
        |  Arduino Nano: wheel PID, encoders,      |
        |  0.3 s command watchdog -> L298N motors  |
        +------------------------------------------+
```

## The network

One Wi-Fi network holds everything: the robot, the laptop and every phone. The Pi joins the
network it was flashed with by itself (ask the team for its name and password), so that is
the network to create: a phone hotspot with mobile data (recommended: the Pi then gets the
right time) or the laptop's own hotspot (`scripts/event.sh hotspot NAME PASSWORD`).

| What | Where | How to reach it |
|---|---|---|
| Robot (Pi) | `dvx.local` | `ssh dvx@dvx.local` (keys only; ask to have yours added) |
| Laptop app | the laptop's address, port 8000 | printed in the terminal and as a QR on `/team` |
| ROS 2 | domain 6 | `export ROS_DOMAIN_ID=6` in every laptop terminal |

## Who runs what (only one of each)

| Job | Runs on | Started by | Only one? |
|---|---|---|---|
| Wheels, lidar, TF | Pi | `ros2 launch dvx_ugv_bringup real_robot.launch.py` (over SSH) | Yes: two copies fight over the serial ports |
| Map + navigation | Laptop | the app's **Start mapping + navigation** button | Yes: two maps disagree |
| DVX Delivery app | Laptop | `scripts/event.sh start` | Yes |
| Driving by hand | Team page joystick | one team member | Yes: two drivers make the robot jerk |
| Watching (RViz, `ros2 topic echo`) | any laptop on the Wi-Fi, domain 6 | anyone | No, as many as you like |
| Ordering | any phone on the Wi-Fi | judges | No |

## One command (DVX UGV)

`config/event.env` holds this robot's settings (ROS_DOMAIN_ID 6, `dvx@dvx.local`, optional lidar offset override).

```bash
scripts/event.sh up            # start the robot over SSH, wait for its data, start the app
scripts/event.sh robot-status  # is the robot's software running?
scripts/event.sh robot-stop    # stop all of it (never leave two copies running)
```

Lidar offset: on 4 Dec 2026 a test drive showed the Camsense X1 driver's 180 degree offset
puts the room back to front on this mount; 0 is right (a turn test confirmed the direction
setting). Fixed in the robot's code by delivery-ugv PR #2 (merged 4 Dec 2026, rebuilt on the Pi);
`LIDAR_OFFSET_DEG` in `config/event.env` can still override it.

## Screens

| Address | Who | What |
|---|---|---|
| `/` | customers | order, pick a spot, track, unlock |
| `/team` | DVX team (PIN) | STOP, start SLAM and Nav2, joystick, spots, orders, shift |
| `/gate` | security post (PIN) | rider handovers, load and send DVX |
| `/desk` | security desk (PIN) | live map, STOP, battery, chain of custody, CSV |
| `/store` | a shop (PIN) | load DVX in store pickup mode |
| `/api/partner/orders` | partner apps (key) | send orders in, read their status |

## Start-up order (event day)

1. Power the robot on its taped start mark, facing the same way as in rehearsal.
2. Hotspot on; laptop joins it.
3. `scripts/event.sh pi-time dvx@dvx.local` if the hotspot has no internet (the Pi has no
   clock battery; a wrong clock makes SLAM and Nav2 drop its data). Asks for the Pi's password.
4. Start the robot software over SSH (see the table).
5. `export ROS_DOMAIN_ID=6`, then `scripts/event.sh check`: `/scan`, `/odom` and TF all ok.
6. `scripts/event.sh start`, open `/team`, press **Start mapping + navigation**, wait for
   five green lights.
7. Drive one slow lap by hand; save a spot at each table ("Save at robot"); print the codes
   if there is a printer.
8. Show the customer QR code. Keep someone on STOP (button or space bar).

## What happens during one order

1. A judge scans a table code (or picks a spot) and orders: the phone sends it to the app.
2. The app queues the order and sends Nav2 a goal. If the spot is outside the map so far,
   it sends the robot toward it and re-aims every 2 s as the map grows.
3. Nav2 plans and publishes `/cmd_vel`; the Pi's diff_drive_controller turns it into wheel
   speeds; the Nano runs the motors.
4. The lidar and wheels report back; slam_toolbox updates the map and the robot's place on it;
   the phones show the robot, its path and the time left.
5. If the robot stalls for 20 s, the app backs it out and routes it around clutter itself.
6. On arrival the judge types the 4-digit code (5 wrong tries lock the order); the robot goes home.

## Safety layers

- STOP on the team page (and the space bar) cancels navigation and halts the wheels.
- The joystick sends nothing unless held; it stops within 0.4 s of letting go.
- diff_drive_controller stops if `/cmd_vel` goes quiet for 0.5 s; the Nano's own watchdog is 0.3 s.
- Nav2 speed limit 0.25 m/s. Planned for the pilot build: a physical e-stop and a
  low-voltage cutoff.

## Known gaps and next steps

- First real-floor run with the app (so far: simulation with the real SLAM and Nav2, plus the
  real robot streaming to the laptop).
- The laptop runs Humble and the robot Jazzy: tested, the topics the app needs work.
  Controller statistics topics print harmless "sequence size" warnings.
- The Pi's clock does not sync on hotspots that block NTP: `event.sh pi-time` each boot.
- The robot has no battery reading yet: a voltage divider on the Nano plus a
  sensor_msgs/BatteryState topic would light up the app's battery check and low-battery stop.
- The cargo bay lock in the app needs a lock on the robot behind a std_srvs/SetBool service.
- One robot per site for now; a fleet (orders to the nearest free robot) comes after the pilot.
