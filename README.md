# monolaunch

monolaunch is a replacement for roslaunch files. You write launch logic in Python instead of XML, and monolaunch generates a plain roslaunch file and runs it.

The structure is the same as roslaunch (almost every tag has a matching function), but we fix some odd behaviors and add parameter resolving, resource management, remote roscore launching and more.

- [Prerequisites](#prerequisites)
- [Quick start](#quick-start)
- [Reference](#reference)
- [Rules for running the generated launch file](#rules-for-running-the-generated-launch-file)
- [Further reading](#further-reading)

## Prerequisites

`ros-noetic`, `ssh`, `sshpass`, `rsync`.

monolaunch relies on roslaunch internals and has only been tested on ROS Noetic (see [Implementation notes](./docs/monolaunch.md#implementation-notes)).

## Quick start

### 1. The old launch file

```xml
<launch>
  <arg name="vehicle_name" default="$(env vehicle_name)"/>
  <arg name="vins_config" default="$(env vins_config)"/>
  <arg name="rosconsole_config" default="$(env rosconsole_config)"/>

  <machine
    name="$(arg vehicle_name)"
    user="$(env vehicle_machine_user)"
    address="$(env vehicle_machine_address)"
    env-loader="$(env vehicle_machine_env_loader)"
    />

  <group ns="$(arg vehicle_name)">
    <arg name="feature_topic_expr" default="__import__('yaml').safe_load(open(vins_config)).get('feature_topic', '')"/>
    <arg name="feature_topic" default="$(eval eval(feature_topic_expr))"/>

    <arg name="use_external_features_expr" default="__import__('yaml').safe_load(open(vins_config)).get('use_external_features', False)"/>
    <arg name="use_external_features" default="$(eval eval(use_external_features_expr))"/>

    <group unless="$(eval bool(feature_topic) if use_external_features else True)">
      <node error="feature_topic should be given if use_external_features is true"/>
    </group>

    <arg name="camera_topics_expr" default="__import__('yaml').safe_load(open(vins_config)).get('camera_topics', [])"/>
    <arg name="camera_topics" default="$(eval eval(camera_topics_expr))"/>

    <arg name="camera_topics_remaps" default="$(eval
      ' '.join(
        f'~input_{i}/image_raw:={t}'
        for i, t in enumerate(camera_topics.split('\n'))
      )
    )"/>
    <node
      machine="$(arg vehicle_name)"
      name="vins"
      pkg="vins"
      type="vins_node"
      args="$(arg camera_topics_remaps)">
      <env name="ROSCONSOLE_CONFIG_FILE" value="$(arg rosconsole_config)"/>
      <rosparam command="load" file="$(arg vins_config)"/>
      <remap from="~concat/image_raw" to="camera/concat/image_raw"/>

      ...
```

This is ugly and abuses `eval` heavily (see [Why monolaunch](./docs/rationale.md)).

### 2. The same launch logic in monolaunch

```python
from monolaunch.monolaunch import *

def drone_vins(vins_config: Link, rosconsole_config: Path, vehicle_name: str, vehicle_machine_uri: str):
    with machine(vehicle_machine_uri, name=vehicle_name), group(ns=vehicle_name):
        if get_value(vins_config / "use_external_features", bool):
            assert get_value(vins_config / "feature_topic", str), "feature_topic should be given if use_external_features is true"

        with node(name="vins", pkg="vins", type="vins_node"):
            set_env({'ROSCONSOLE_CONFIG_FILE': str(rosconsole_config)})
            load_param({'~': vins_config})
            remap({
                '~concat/image_raw': 'camera/concat/image_raw',
                **{
                    f'~input_{i}/image_raw': t
                    for i, t in enumerate(get_value(vins_config / "camera_topics", list))
                },
            })

            ...
```

Clean and readable. You can also use the converter `launch_converter.py` (written with the help of AI) to migrate existing launch files. Its output is only a starting point and is unlikely to run as-is, so treat it as a migration aid and review the result by hand.

### 3. The entry point

To make the script launchable, write a main function:

```python
@launch
def main():
    import argparse
    argparser = argparse.ArgumentParser()
    argparser.add_argument("--config")
    args = argparser.parse_args()

    with machine("machine://localhost/wks/devel/setup.bash?=setup", name="local"):
        config = Link.parse(args.config)
        vins_config = config / "vins"
        rosconsole_config = Path(get_value(config / "rosconsole", str))
        vehicle_name = get_value(config / "vehicle_name", str)
        vehicle_machine_uri = get_value(config / "vehicle", str)

        drone_vins(vins_config, rosconsole_config, vehicle_name, vehicle_machine_uri)

        ...
```

You should put the `local` machine at the top level. Everything else goes inside it.

Run the script to launch your nodes. It generates one launch file and launches it from the current working directory.

The generated launch file contains everything it needs: remote roscore launching, parameter resolving, resource synchronization, network settings, and so on. It can be moved to any location on the same machine, but we recommend running the launch script every time instead.

You don't need to configure the network to run a launch script or its generated launch file. All network settings are embedded in it. In return:

- Leave `ROS_MASTER_URI` untouched.
- Don't pass `--wait` yourself.
- Don't feed the launch file to `roslaunch` via piping (`roslaunch ... - < xxx.launch`).


## Further reading

- [Why monolaunch](./docs/rationale.md): what is wrong with launch files and what the design aims for.
- [Monolaunch](./docs/monolaunch.md): how remap, param, machine, resources and logging work, and what differs from roslaunch.
- [Monoparam](./docs/monoparam.md): the yaml dialect (`!include`, `!merge`, `!resource`) and json schema support.
- [Guide](./docs/guide.md): a practical guide to structuring your config.
