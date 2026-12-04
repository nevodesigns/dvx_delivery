#!/usr/bin/env bash
# Event day helper for the laptop that runs SLAM, Nav2 and DVX Delivery.
#
#   scripts/event.sh hotspot NAME PASSWORD   make this laptop a Wi-Fi hotspot (the robot's network)
#   scripts/event.sh hotspot-off             back to normal Wi-Fi
#   scripts/event.sh pi-time USER@PI         copy this laptop's clock to the Pi (no internet, no NTP)
#   scripts/event.sh check                   is the robot's data arriving? (/scan, /odom, TF)
#   scripts/event.sh start                   start DVX Delivery for the DVX UGV
#   scripts/event.sh robot-start             start the robot's software on the Pi (over SSH)
#   scripts/event.sh robot-stop              stop all of the robot's software on the Pi
#   scripts/event.sh robot-status            is the robot's software running?
#   scripts/event.sh up                      robot-start, wait for its data, then start
#   scripts/event.sh restart                 stop the app (and its SLAM + Nav2) if running, then start
#
# Settings: config/event.env (ROS_DOMAIN_ID, PI, LIDAR_OFFSET_DEG), then the environment:
# WS (workspace, default ~/dvx_ugv_ws), PORT (default 8000), DVX_TEAM_PIN (fixed team PIN).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -f "$HERE/../config/event.env" ] && . "$HERE/../config/event.env"

WS=${WS:-$HOME/dvx_ugv_ws}
PORT=${PORT:-8000}
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-0}
PI=${PI:-}
# The robot is on another machine: discovery must reach the network.
unset ROS_LOCALHOST_ONLY ROS_AUTOMATIC_DISCOVERY_RANGE

ros_env() {
  if [ -z "$ROS_DISTRO" ]; then
    for d in lyrical kilted jazzy humble; do
      [ -f /opt/ros/$d/setup.bash ] && { source /opt/ros/$d/setup.bash; break; }
    done
  fi
  if [ ! -f "$WS/install/setup.bash" ]; then
    echo "No built workspace at $WS (set WS=...)."; exit 1
  fi
  source "$WS/install/setup.bash"
}

wifi_dev() {
  nmcli -t -f DEVICE,TYPE device | awk -F: '$2=="wifi"{print $1; exit}'
}

# [x]yz: the pattern does not match the shell that runs pkill/pgrep (its own command line has it).
ROBOT_PROCS='[r]os2 launch dvx_ugv_bringup|[r]os2_control_node|[c]amsense_x1_node|[r]obot_state_publisher|[c]ontroller_manager/spawner'

robot_running() {
  ssh -o BatchMode=yes -o ConnectTimeout=8 "$PI" "pgrep -f '[r]os2_control_node' >/dev/null"
}

case "$1" in
  robot-status)
    if robot_running; then echo "Robot software is running on $PI."; else echo "Robot software is NOT running on $PI."; fi
    ;;
  robot-stop)
    ssh -o BatchMode=yes -o ConnectTimeout=8 "$PI" "pkill -INT -f '$ROBOT_PROCS'; sleep 4; pkill -9 -f '$ROBOT_PROCS'; true"
    echo "Robot software stopped on $PI."
    ;;
  robot-start)
    if robot_running; then echo "Robot software is already running on $PI (only one copy may run)."; exit 0; fi
    # Started detached on the Pi; logs in ~/real_robot.log (and ~/lidar.log).
    if [ -n "$LIDAR_OFFSET_DEG" ]; then
      remote="source /opt/ros/jazzy/setup.bash; source ~/dvx_ugv_ws/install/setup.bash; export ROS_DOMAIN_ID=$ROS_DOMAIN_ID
        setsid nohup ros2 launch dvx_ugv_bringup real_robot.launch.py lidar:=false > ~/real_robot.log 2>&1 < /dev/null &
        CFG=~/dvx_ugv_ws/install/camsense_x1_ros2/share/camsense_x1_ros2/config/camsense_x1.yaml
        setsid nohup ros2 run camsense_x1_ros2 camsense_x1_node --ros-args -r __node:=camsense_x1 --params-file \$CFG -p port:=/dev/ttyUSB0 -p frame_id:=lidar_link -p topic:=scan -p angle_offset_deg:=$LIDAR_OFFSET_DEG > ~/lidar.log 2>&1 < /dev/null &"
    else
      remote="source /opt/ros/jazzy/setup.bash; source ~/dvx_ugv_ws/install/setup.bash; export ROS_DOMAIN_ID=$ROS_DOMAIN_ID
        setsid nohup ros2 launch dvx_ugv_bringup real_robot.launch.py > ~/real_robot.log 2>&1 < /dev/null &"
    fi
    ssh -o BatchMode=yes -o ConnectTimeout=8 -f "$PI" "$remote" > /dev/null 2>&1
    echo "Robot software starting on $PI (about 30 s). Then: $0 check"
    ;;
  restart)
    if pgrep -f '[d]vx_delivery/server|[r]os2 run dvx_delivery server' >/dev/null; then
      echo "Stopping the running DVX Delivery (and its SLAM + Nav2)..."
      pkill -INT -f '[d]vx_delivery/server|[r]os2 run dvx_delivery server' || true
      for i in $(seq 1 20); do pgrep -f '[d]vx_delivery/server' >/dev/null || break; sleep 0.5; done
      pkill -INT -f '[n]av_twist_relay.launch|[s]lam_nav.launch' || true
      sleep 2
    fi
    exec "$0" start
    ;;
  up)
    "$0" robot-start
    ros_env
    echo "Waiting for the robot's data..."
    for i in $(seq 1 12); do
      if timeout 6 ros2 topic echo --once /odom --no-arr >/dev/null 2>&1; then break; fi
      sleep 4
    done
    "$0" check
    exec "$0" start
    ;;
  hotspot)
    [ -n "$2" ] && [ -n "$3" ] || { echo "Usage: $0 hotspot NAME PASSWORD"; exit 1; }
    DEV=$(wifi_dev)
    nmcli device wifi hotspot ifname "$DEV" con-name dvx-hotspot ssid "$2" password "$3"
    sleep 2
    IP=$(ip -4 -o addr show "$DEV" | awk '{print $4}' | cut -d/ -f1)
    echo
    echo "Hotspot \"$2\" is on. This laptop is $IP."
    echo "The robot joins by itself. Phones: join \"$2\", then open http://$IP:$PORT/"
    echo "No internet here, so the Pi's clock may be wrong: run  $0 pi-time USER@PI"
    echo "(find the Pi's address with:  ip neigh show dev $DEV)"
    ;;
  hotspot-off)
    nmcli connection down dvx-hotspot || true
    echo "Hotspot off. Reconnect to your usual Wi-Fi from the system menu."
    ;;
  pi-time)
    [ -n "${2:-$PI}" ] || { echo "Usage: $0 pi-time USER@PI"; exit 1; }
    # SLAM and Nav2 match the Pi's timestamps against this laptop's clock: a Pi that
    # booted without internet (no clock battery) can be hours off, and then nothing works.
    ssh -t "${2:-$PI}" "sudo date -u -s @$(date -u +%s) && date"
    ;;
  check)
    ros_env
    echo "ROS_DOMAIN_ID=$ROS_DOMAIN_ID ($ROS_DISTRO). Listening for the robot's data..."
    for t in /scan /odom; do
      if timeout 6 ros2 topic echo --once "$t" --no-arr >/dev/null 2>&1; then
        echo "  $t ok"
      else
        echo "  $t NOT RECEIVED"
      fi
    done
    if timeout 6 ros2 run tf2_ros tf2_echo odom base_footprint 2>&1 | grep -q Translation; then
      echo "  TF odom -> base_footprint ok"
    else
      echo "  TF odom -> base_footprint NOT RECEIVED"
    fi
    echo "If something is missing: same Wi-Fi? same ROS_DOMAIN_ID? real_robot.launch.py running on the Pi?"
    ;;
  start)
    ros_env
    CFG=$(ros2 pkg prefix dvx_delivery)/share/dvx_delivery/config/dvx_ugv.yaml
    echo "ROS_DOMAIN_ID=$ROS_DOMAIN_ID ($ROS_DISTRO). Open the team page, then press Start mapping + navigation."
    exec ros2 run dvx_delivery server --config "$CFG" --port "$PORT"
    ;;
  *)
    sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
    ;;
esac
