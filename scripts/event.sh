#!/usr/bin/env bash
# Event day helper for the laptop that runs SLAM, Nav2 and DVX Delivery.
#
#   scripts/event.sh hotspot NAME PASSWORD   make this laptop a Wi-Fi hotspot (the robot's network)
#   scripts/event.sh hotspot-off             back to normal Wi-Fi
#   scripts/event.sh pi-time USER@PI         copy this laptop's clock to the Pi (no internet, no NTP)
#   scripts/event.sh check                   is the robot's data arriving? (/scan, /odom, TF)
#   scripts/event.sh start                   start DVX Delivery for the DVX UGV
#
# Settings (environment): WS (workspace, default ~/dvx_ugv_ws), ROS_DOMAIN_ID (must match
# the Pi, default 0), PORT (default 8000), DVX_TEAM_PIN (optional fixed team PIN).
set -e

WS=${WS:-$HOME/dvx_ugv_ws}
PORT=${PORT:-8000}
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-0}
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

case "$1" in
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
    [ -n "$2" ] || { echo "Usage: $0 pi-time USER@PI"; exit 1; }
    # SLAM and Nav2 match the Pi's timestamps against this laptop's clock: a Pi that
    # booted without internet (no clock battery) can be hours off, and then nothing works.
    ssh -t "$2" "sudo date -u -s @$(date -u +%s) && date"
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
