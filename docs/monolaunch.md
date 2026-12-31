# Monolaunch

This document explains how monolaunch works in detail: what roslaunch does for each feature, what is awkward about it, and how monolaunch changes it.

The yaml side (`!include`, `!merge`, `!resource`, schema) is covered in [Monoparam](./monoparam.md).

- [Process](#process)
- [Remap](#remap)
- [Param](#param)
- [get_value](#get_value)
- [Launch prefix](#launch-prefix)
- [Logger](#logger)
- [Machine](#machine)
- [Resource](#resource)
- [Implementation notes](#implementation-notes)


## Process

A launch script runs in two phases:

| Phase      | Steps                                                                                                  |
| ---------- | ------------------------------------------------------------------------------------------------------ |
| Generation | Run the generation code (it is rerun once after hitting the `local` machine for the first time). Construct the launch file. |
| Launch     | Relaunch with the roscore prefix (first time only). Resolve parameters. Synchronize resources. Launch nodes. |

Use `--dry-run` to stop early:

| Option         | Runs until                                                                                           |
| -------------- | ---------------------------------------------------------------------------------------------------- |
| `--dry-run 1`  | the launch file is generated                                                                         |
| `--dry-run 2`  | parameters are resolved                                                                              |
| `--dry-run 3`  | resources are synchronized                                                                           |
| `--dry-run -1` | synchronizes the latest logs according to the latest generated launch file (it does not generate a new one) |

Other options:

| Option               | Effect                                                                                                         |
| -------------------- | -------------------------------------------------------------------------------------------------------------- |
| `--relaunch`         | skips generation and runs the last generated launch file in the current working directory                      |
| `--reuse-resolved`   | loads the last resolved yaml instead of resolving parameters again, if none of the files it depends on changed |
| `--skip-sync`        | skips resource synchronization, assuming resources on all machines are up to date                              |
| `--no-sync-compress` | transfers resources without compression (compression is on by default, which helps on WiFi)                    |
| `--gen-verbose`      | prints full warnings with stack traces during generation                                                       |

Options can be combined: `--relaunch --reuse-resolved --skip-sync` starts the last launch with almost no preparation. Each one trusts that something has not changed, so drop it when the trust no longer holds: `--relaunch` uses the old launch script output, `--skip-sync` the old resources. `--reuse-resolved` checks for itself: it compares the checksums of all yaml and schema files that the resolved yaml was built from, and resolves again if any differ. It does not notice changes to monolaunch itself.

The parameters of the launch function become command line options, so the script doesn't need its own `argparse`:

```python
@launch
def main(config: str, rate: float = 10.0, mock: bool = False):
    ...
```

gives `--config STR` (required, because it has no default), `--rate FLOAT` and `--mock`. Supported annotations are `str` (also the default without annotation), `int`, `float` and `bool`. A `bool` becomes a flag, or `--no-<name>` if it defaults to `True`. Underscores in names become dashes. Remaining arguments are passed to `roslaunch`. With `--relaunch` the launch function is not called, but its options are still parsed and dropped, so they never reach `roslaunch`. Parsing `sys.argv` inside the launch function breaks `--relaunch` for the same reason.

Keep in mind that monolaunch is a launch file *generator*: you are constructing a launch file, not launching nodes directly. Only a few operations happen in the launch phase:

- `load_param` and `load_logger` only record which file will be loaded. The yaml files are actually loaded in the launch phase.
- `launch_prefix` functions run right before the node is launched.
- Parameter resolving and resource synchronization also run in the launch phase, but before roscore is ready.


## Remap

### How roslaunch works

- A `<remap>` tag affects only what follows it within its scope (launch, group, node). It also affects nested groups and the contents of includes.
- A remap outside a node behaves as if it were moved into the node scope:
  ```xml
  <remap .../>
  <node ...>
  </node>
  ```
  acts like
  ```xml
  <node ...>
      <remap .../>
  </node>
  ```
- To resolve a name, roslaunch expands names under the node and then looks for a matching mapping. For example, under a node `/ns/node_name`, resolving `sub/field` first expands it to `/ns/sub/field`. The remap `field` -> `/another` is expanded to `/ns/field` -> `/another`. This differs from `/ns/sub/field`, so nothing changes.

  The full expansion rule:
  - Starts with `/`: no expansion.
  - First element starts with `~`: prepend namespace and node name.
  - Otherwise: prepend namespace.
  - Special cases:
    - `abc//efg` -> `abc/efg` (warning, still works)
    - `/~abc/efg` -> `/~abc/efg` (unusable)
    - `~/abc/efg` -> `/abc/efg` (surprising)

### What is wrong with it

The biggest mistake is the expansion timing. A remap is expanded under the *node it applies to*, not where the remap tag is written.

- **Relative remaps depend on the node.** In `<remap from="~sub/field" .../>`, `~` refers to every node in the affected region, so a relative remap outside a node scope can give unexpected results.
- **You must know where the namespace ends and the topic path begins**, even though they are equivalent for connection purposes. A node `/ns/node_name` with topic `sub/field` differs from a node `/ns/sub/node_name` with topic `field`:
  - `<remap from="sub/field" .../>` only works on the first.
  - `<remap from="field" .../>` only works on the second.
  - `<remap from="/ns/sub/field" .../>` works on both.
- **Namespacing an include changes full topic paths**, so the only reliable way to write a reusable launch file with remaps is to use relative remaps, and since those depend on the node, to put each remap into the node itself.
- **Remaps don't apply to the topics below a name.** `<remap from="sub" .../>` doesn't apply to `sub/topic`. To remap a family of topics you must remap each one, and add remaps by hand whenever topics are added. (Organizing topics by namespace is only more pleasing to the eye.)

  There is one exception: if you remap `camera/image_raw`, image_transport detects the remap programmatically and remaps the related topics (`camera/camera_info`, `camera/image_raw/compressed`, ...) for you. That is custom magic, not a universal mechanism.
- **Chaining is inconsistent.**
  ```xml
  <remap from="a" to="b"/>
  <remap from="b" to="c"/>
  ```
  maps topic `a` to `c`, and the order doesn't matter. But with three steps
  ```xml
  <remap from="a" to="b"/>
  <remap from="b" to="c"/>
  <remap from="c" to="d"/>
  ```
  `a` still maps to `c`, not `d`. Meanwhile `rospy.resolve_name('a')` maps only once and returns `'b'`. Loops (`a -> b`, `b -> a`) are accepted, and it is unclear where they end up. For conflicting remaps (`a -> b`, `a -> c`), the later one wins. Parameters can be remapped too, but they never chain: the first example maps parameter `a` to `b`.

### What monolaunch does

Remaps are always expanded under the **current scope**. You can inspect which path is remapped to where, without knowing which part is the namespace and which is the topic path.

monolaunch also chains mappings (fixing the `rospy.resolve_name` discrepancy) and detects loops. We still don't recommend remapping with absolute paths.


## Param

### How roslaunch works

- **Outside the node's private scope**, absolute names are not expanded, and relative names are prefixed with the current namespace:
  ```xml
  <group ns="/current/ns">
    <param name="sub/field" .../>
  </group>
  ```
  becomes
  ```xml
  <param name="/current/ns/sub/field" .../>
  ```
- **Inside the node's private scope**, names are always prefixed with the private namespace:
  ```xml
  <node ns="/current/ns" name="node_name" ...>
    <param name="/sub/field" .../>
  </node>
  ```
  becomes
  ```xml
  <param name="/current/ns/node_name/sub/field" .../>
  ```
- **A name prefixed with `~`** applies to every node after the tag in the current scope:
  ```xml
  <param name="~sub/field" .../>
  <node ns="/current/ns" name="node_name" .../>
  ```
  becomes
  ```xml
  <node ns="/current/ns" name="node_name" ...>
    <param name="sub/field" .../>
  </node>
  ```
- **`<param>` replaces everything below its name**, unlike `rosparam set`:
  ```xml
  <param name="/a/b" type="int" value="1"/>
  <param name="/a" type="yaml" value="{c: 2}"/>
  ```
  roslaunch prints confusing output
  ```
  PARAMETERS
   * /a/b: 1
   * /a: {'c': 2}
  ```
  and `rosparam get /a` returns `{c: 2}` instead of `{b: 1, c: 2}`. With `rosparam set` the result is merged:
  ```bash
  rosparam set /a/b 1
  rosparam set /a '{c: 2}'
  rosparam get /a # => {b: 1, c: 2}
  ```
  With the two tags swapped, you get `WARNING: parameter [/a/b] conflicts with parent parameter [/a]`, and `rosparam get /a` returns `{b: 1, c: 2}`.

### Param and remap rules differ

Although param names and remap names look alike, they follow different rules:

| Situation                       | `<param>` name                              | `<remap>` name                                  |
| ------------------------------- | ------------------------------------------- | ----------------------------------------------- |
| Outside a node                  | Expanded under the current scope            | Expanded under the node it applies to           |
| Prefixed with `~`               | Applied to later nodes                      | Expanded under the private namespace            |
| Inside a node                   | Always expanded under the private namespace | No different from outside a node                |

### What monolaunch does

Names are always expanded under the current namespace (or the current private namespace if prefixed with `~`). `~/field` and `~field` are equivalent: `~` is simply replaced with `/ns/node_name/`.

There is no way to apply a param to every node in a region. (If you need that, set it per node.)

Use `set_param` and `load_param`. Values may be nested:

```python
set_param({
    "nested": {
        "field_1": "nested",
        "field_2": "fields",
        "field_3": "are",
        "field_4": "valid",
    },
    "path/to/field": "folded path is also valid",
    "path/to": {
        "another/field": "nested folded path? of course!",
        "": "this is an empty path, not an empty map key",
    },
    "~": {
        "field": "yes, this is equivalent to ~field",
        "note": "`~` can only be used at the first level of the dictionary",
    },
    "not_array/0/x": "numbers are treated as map keys, so this refers to curr_param['not_array']['0']['x']",
})
```

`load_param` treats its values as files to load:

```python
load_param({"another/path": "file/path/to/subconfig.yaml#/sub/field"})
```

This loads `file/path/to/subconfig.yaml`, takes the field `/sub/field`, and puts it at `another/path`.

#### Param paths versus JSON pointers

A param path (as in `rosparam get /a/b/c` or `<param name="/a/b/c">`) is a sequence of map keys separated by `/`. Numbers are map keys too, and empty keys are stripped. This is slightly different from a JSON pointer:

| | Param path | JSON pointer |
| --- | --- | --- |
| `.../not_array/0/x` | `0` is always a map key | `0` is an array index if `not_array` is an array; decided on access |
| `a/b//c` vs `a/b/c` | identical (empty keys stripped) | different (empty string is a key) |

`set_param` and `load_param` follow param-path rules for their *names*, matching `rosparam`, `<param>`, rospy and roscpp. As a result you can't set a map key like `a/b/c` or an empty string through them. It is still possible via yaml (`<param name="bad_map" value="{'a/b/c': abc, '': empty}" type="yaml"/>`), but you can then only access it from roscpp/rospy as a whole map.

#### How parameters are actually set

monolaunch does not call the `rosparam` command. It aggregates everything into a single param file using `!include` and `!merge`, and resolves it before launch. For included launch files, parameters are extracted during generation and merged into the aggregated param file. The aggregated file is loaded at the **end** of the generated launch file, so that our parameters apply instead of being overridden by `include` tags.

<!-- TODO: finish it
source yaml files, resolved yaml file and ros parameter server can be synchronized dynamically.
to use this function, user need to launch param_loader on launcher machine:
```python
with node(pkg="monolaunch", type="param_loader.py", ...):
    pass
```
-->


## get_value

### Motivation

yaml files are heavily used to control node behavior, but roslaunch gives them no way to influence the launch itself. Say you have `config.yaml#/vehicle/flight_stack` and want to launch different nodes depending on it. You would need:

```xml
<arg name="vehicle_flight_stack" default="..."/>
<group if="$(eval vehicle_flight_stack == 'px4')">
  <node name="mavros" .../>
</group>
<group if="$(eval vehicle_flight_stack == 'apm')">
  <node name="mavros" .../>
</group>
```

and you would have to pass `vehicle_flight_stack` manually instead of reading it from the yaml file. `<param>` and `<rosparam>` load yaml files, but no tag reads them into an arg, so you end up abusing `eval` (see [Why monolaunch](./rationale.md)):

```xml
<arg name="config_expr" default="__import__('yaml').safe_load(open(config))"/>
<arg name="vehicle_flight_stack" default="$(eval eval(config_expr)['vehicle']['flight_stack'])"/>
```

If a configuration value only affects *how* a node runs (not *what* is launched), just use `<param>`/`<rosparam>`. Reading yaml into args is needed when a value must reach environment variables or arguments (for example `ROSCONSOLE_CONFIG_FILE`, or the `static_transform_publisher` node).

### Usage

In monolaunch, args are just Python variables, and `get_value` reads data from a yaml file:

```python
subfield = get_value("file/path/to/userconfig.yaml#/sub/field", int)
set_param({"sub/field": subfield + 1})
```

The `int` ensures the type of `subfield`. With `get_value`, the launch control flow can depend on user configuration.

Important points:

- **Values are read during generation.** Parameters cannot be read back after `set_param`/`load_param`, because the actual parameters are set during the launch phase. Instead, extract the data from the yaml file and set it as a parameter, as above.
- **`set_param` is frozen at generation, `load_param` is not.** `load_param` loads the yaml file during the launch phase, so you can edit that file and relaunch without regenerating. A value passed through `get_value` into `set_param` (or into env/args) will not change until you generate again.
- **`!resource` values return the original uri.** Local file uris are rewritten on the parameter server so that remote nodes can reach the synchronized resource (see [Resource](#resource)), but `get_value` gives you the original string. A plain string looks the same, so if you use the value as a path, get it by `get_value(link, Resource)`. It returns a `Resource` (`.uri`, `/` to append a path, and `.need_sync()` to tell whether it is a local file that has to be synchronized), and raises `TypeError` if the value is not tagged with `!resource`. Then the meaning is clear: `file://` is a path on the local machine, and `ros_home://` is a path on the machine that uses it. `monolaunch.monoparam.retrieve_resource(resource)` resolves it on the local machine.
- **Don't read the whole file.** Getting a value from the root resolves all contents in depth:
  ```python
  userconfig = get_value("file/path/to/userconfig.yaml", dict)
  set_param({"sub/field": userconfig["sub"]["field"] + 1})
  ```
  This is not a good pattern, since the code now potentially depends on every configuration. Prefer `load_param` for the specific part, so that changed configuration takes effect after the generation phase.
- **Special fields** let you query structure instead of content:
  ```python
  keys = get_value("file/path/to/userconfig.yaml#/sub/struct/__keys__", list)        # keys of a map
  length = get_value("file/path/to/userconfig.yaml#/sub/list/__len__", int)          # length of a seq
  typename = get_value("file/path/to/userconfig.yaml#/sub/data/__class__", str)      # type name of a field
  dunder_len = get_value("file/path/to/userconfig.yaml#/sub/escape/__len__/__self__", int)  # __self__ escapes a special field
  ```

### Link objects

Use a `Link` for the combination of a file and a JSON pointer. It can be extended like `pathlib.Path`:

```python
userconfig = Link.parse("file/path/to/userconfig.yaml")
subfield = userconfig / "sub" / "field"
set_param({"sub/field": get_value(subfield, int)})
load_param({"sub/field": subfield})
```

A link can carry a JSON schema:

```python
userconfig = Link.parse("file/path/to/userconfig.yaml").with_schema("file/path/to/user.schema.json")
subfield = userconfig / "sub" / "field"
set_param({"sub/field": get_value(subfield, int)})
load_param({"sub/field": subfield})
```

Now `get_value` and `load_param` check values against the schema. Because the type is known, a field that is absent or `null` is filled with the correct default, and any default described in the schema is used. Define defaults in the schema instead of writing magic numbers in code. The schema is therefore more than an annotation: it changes the behavior of `get_value`. See [Schema](./monoparam.md#schema) and [Access](./monoparam.md#access).


## Launch prefix

A node process takes four kinds of input: environment variables, command arguments, ROS parameters and files. In roslaunch they are set by the `<env>` tag, the `args` attribute of `<node>`, `<param>`/`<rosparam>`, and resource uris.

Launch environment variables and launch arguments can flow into env/args/param easily, but values from yaml files cannot flow into env/args directly. In monolaunch this is possible through `get_value`, which is evaluated during generation.

Things get more complicated when files are involved. Parameters that contain resource paths are handled by monoparam and monoresource, which synchronize the files to the right place. That does not work for env/args (for example `ROSCONSOLE_CONFIG_FILE`, or `rviz -d <config.rviz>`): if you obtain a path with `get_value` and put it into env/args, the resource uri has not been resolved yet (`file://...` has not become `ros_home://...`), because that happens later than generation.

The best time to set env/args in that case is right before the node starts, which is what a launch prefix does. Logger settings are applied the same way.

Writing a launch-prefix script for each case and managing them across machines is tedious, so monolaunch provides a decorator that lets you write launch prefixes in Python:

```python
@launch_prefix
def rviz_init(ns, delay):
    import rospy
    import rospkg
    import os
    import sys
    import time
    rviz_config = rospy.get_param(f"{ns}/rviz_config")  # you can read parameters
    rosconsole_config = rospy.get_param(f"{ns}/rosconsole_config")
    ros_home = rospkg.get_ros_home() + "/"
    rviz_config = ros_home + rviz_config[len("ros_home://"):] # manually resolve ros_home://
    rosconsole_config = ros_home + rosconsole_config[len("ros_home://"):]
    assert sys.argv[0] == "/opt/ros/noetic/lib/rviz"
    sys.argv[1:1] = ["-d", rviz_config]  # you can modify command arguments
    os.environ["ROSCONSOLE_CONFIG_FILE"] = rosconsole_config  # you can change environment variables
    time.sleep(float(delay))  # you can wait

with node(name="rviz", pkg="rviz", type="rviz", launch_prefix=rviz_init(ns(), str(1.5))):
    set_param({"rviz_config": Path("config/view.rviz")})
    set_param({"rosconsole_config": Path("config/rosconsole.conf")})
```

The source code is transferred to and executed on the machine the node runs on, which imposes these restrictions:

- The function cannot be a closure.
- Arguments cannot have defaults (a default may refer to an outer variable).
- Arguments must be strings (they are transferred too).
- A module imported at the top of the file is captured and turns the function into a closure. Import inside the function, or use `__import__`.

<!-- TODO: this should be our responsibility -->

### Resolve uris in arguments

A node is supposed to resolve resource uris (`ros_home://`, `package://`, `file://`) by itself. For a program that only accepts paths, use the launch prefix `resolve_args`, which replaces uris of the given resources in the arguments with absolute paths. It can also create directories, like `mkdir -p`:

```python
op_dir = get_value(config / "op_dir", Resource)  # op_dir: !resource ros_home://op
bag = op_dir / "data.bag"
with node(name="record", pkg="rosbag", type="record", args=["-O", bag.uri, "/topic"],
          launch_prefix=resolve_args(bag, mkdirs=[op_dir])):
    pass
```

- Only `Resource` is accepted, not a string, because it is ambiguous where `file://` of a plain string is.
- Uris are resolved on the machine the node runs on. `file://` is a path on the local machine, so it is an error if the node runs on another machine.
- Each uri must be an argument of the node, either `<uri>` or `<name>:=<uri>`. Otherwise the node fails to start.
- Only arguments are supported. A node still has to resolve uris in its parameters.


## Logger

ROS logging has two parts: the rosout mechanism and the language-specific API.

**rosout** is simple: a topic that accepts log messages. Each message has content, location, level and node name (no logger name). The functions that actually log messages differ per language: roscpp uses log4cxx and rospy uses Python's native `logging`.

That means multiple config files for different languages. Fortunately, log4cxx and Python logging are both hierarchical: child loggers can override the configuration of their parents.

**Logger names are inconsistent between languages:**

| Call                                                | Logger name              |
| --------------------------------------------------- | ------------------------ |
| roscpp `ROS_INFO("sth")` in package `planner`       | `ros.planner`            |
| roscpp `ROS_INFO_NAMED("sub", "sth")`               | `ros.planner.sub`        |
| rospy `rospy.loginfo("sth")`                        | `rosout`                 |
| rospy `rospy.loginfo("sth", logger_name="controller")` | `rosout.controller`   |

(The rospy name does not depend on which package the call is in.)

The API-side logger config can be set initially through the environment variables `ROSCONSOLE_CONFIG_FILE` and `ROS_PYTHON_LOG_CONFIG_FILE`. There is no universal way to combine logger settings, and since both variables only accept files, management gets cumbersome with several machines.

monolaunch provides `set_logger` and `load_logger` to configure roscpp and rospy at once from yaml. They behave like `set_param` and `load_param`. The settings apply to all nodes in the scope (they do **not** apply to includes) and can be partially overridden by settings in a sub-scope. For the example above:

```yaml
ros.planner: DEBUG
ros.planner.sub: DEBUG
rosout.controller: DEBUG
```

This is driven by the launch prefix `setup_logger.py`, which generates the logger config for roscpp and rospy from the parameter `~$ros_logger_config` and sets the environment variables.


## Machine

### How roslaunch works

`<machine default="true">` sets the default machine globally, regardless of the scope, namespace or include it is written in (see [ros/ros_comm#1884](https://github.com/ros/ros_comm/issues/1884)).

A multi-machine launch has three roles: **launcher**, **worker** and **master**. They may live on different machines and need different environment setups:

| Role     | Needs                                                                                                                                  |
| -------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| Launcher | `ROS_MASTER_URI` (also passed to the node process) and `ROS_IP` (for the launch server).                                               |
| Worker   | `ROS_IP`, used to advertise topics. It should be set by the env-loader invoked by roslaunch.                                           |
| Master   | `ROS_IP`, used to run roscore. It must match the address in `ROS_MASTER_URI`.                                                          |

If `ROS_IP` is not set (`ROS_HOSTNAME` is used then) or `ROS_MASTER_URI` uses a hostname, you must configure `/etc/hosts` on every machine so that they can find each other. The benefit of `ROS_HOSTNAME` is that it is more robust to network changes. You can configure SSH keys for each worker on the launcher machine so that no plain-text password has to be given to roslaunch.

`rosrun` just searches for and runs an executable, whether or not it is a node. A node without network settings (`ROS_IP`, `ROS_MASTER_URI`) uses localhost. So testing a node locally only requires sourcing `devel/setup.bash`. A multi-machine launch needs extra setup files for `ROS_IP` and `ROS_MASTER_URI`, plus user name, password, address and env-loader path in the machine tags, which is unpleasant.

**Worker.** To launch nodes remotely you write an env-loader script on the remote machine that usually sources the setup script and sets `ROS_IP`. The machine tag's `env-loader` attribute is the absolute path to this file. Network configuration ends up scattered across machines. An env-loader script can be replaced by the trick `bash -c '...' --`, which sources the setup file and assigns `ROS_IP` inline in the launch file.

**Master.** roslaunch starts roscore automatically if none is running, but if `ROS_MASTER_URI` refers to a remote machine, it just waits for it. The community recommends running roscore yourself. I think running roscore alongside roslaunch is better than keeping it up: a long-lived roscore leaves old parameters around, which interfere with the next run and cause awkward bugs. It would be convenient if roscore could be launched remotely.

**Launcher.** Two nodes whose machine tags differ only in env-loader are prefixed with their own env-loader. However, when a node's machine user and address match the current user and localhost, roslaunch runs it directly without the env-loader. Otherwise weird bugs appear due to the difference between composing commands and running commands.

The awkward part: you have to configure `ROS_IP` and `ROS_MASTER_URI` for the launcher and for local nodes, because the env-loader of a machine tag simply doesn't work for local nodes. It is also hard to tell at a glance whether a machine tag is local, and configuring local and remote machines differently is unsatisfying. The best approach is for the launch file to carry its own machine setting: parse the desired machine tag from the launch file and use it to run the launch file itself. Generating the launch file should happen in the same environment, so the generator should also configure its machine settings itself.

### What monolaunch does

`with machine(...)` sets the default machine **in this scope**. To run a node on a machine, enter the machine as a context manager:

```python
with remote_machine:
    with node(name="remote_node"):
        pass
```

Like the `<machine>` tag, `machine(...)` takes explicit arguments (user, password, address, env_loader), or a machine scheme url:

```
machine://usr:psd@addr/path/to/env_loader.sh?arg=arg1&arg=arg2
```

There is also a simplified url:

```
machine://usr@addr/path/to/devel/setup.bash?=setup
```

so that no custom env-loader file needs to be managed. Here the env-loader is expanded to an inline `bash -c '...' --` script that sources `/path/to/devel/setup.bash` and sets `ROS_IP`. On the worker, all you need to do is keep the builds in sync.

#### The `local` machine

Put a machine context named `local` at the top scope:

```python
with machine(..., name="local"):  # its address must be local
    ...  # all nodes should be put under it
```

It describes the launcher's own machine settings. The first time execution reaches this line, the script aborts and runs again with the right env-loader. Therefore, do not put any branch or important operation before it.

#### The master

To launch roscore, add a master node:

```python
with machine(...):  # machine that runs roscore
    with master():  # roscore will be launched on that machine
        pass
```

It is translated into `<master machine="..."/>`, a removed tag that roslaunch skips. A prefix script `with_roscore.py` wraps the command `roslaunch generated_launcher.launch ...`, parses the master tag and launches roscore remotely. (Roslaunch can't normally launch roscore as one of its own nodes; see [Implementation notes](#implementation-notes) for the trick used.)

Usage constraints:

- Just use `roslaunch` on the generated launch file, with the launch file directly after `roslaunch`.
- `ROS_MASTER_URI` must be unset. You don't need to set `ROS_IP` and `ROS_MASTER_URI` for the launcher script; they are configured automatically from the local machine you set.

#### Two reruns

As described in [Process](#process), there are two rerun points:

1. The generation code (your `@launch` function) is rerun after hitting the local machine for the first time. This configures the environment for the generation phase.
2. The generated launch file is relaunched with the roscore prefix for the first time. This configures the environment for the launch phase.


## Resource

Some ROS packages (rviz markers, for example) accept resource uris: `http://<link path>`, `package://<package name>/<relative path>` and `file://<absolute path>`. A file path refers to the local machine, so it doesn't always work in a multi-machine launch. roslaunch has no real resource management, so you would have to synchronize files by hand. (Storing and moving binary data through the parameter server is technically possible, but a bad idea for large data.)

In monolaunch, mark a string as a resource uri with `!resource`. If it is a file path (`file://<relative or absolute path>`), it is synchronized to the proper machine. You can also pass a `Path` object, which is recognized as `!resource file://...`:

```python
set_param({
    "my_resource": Path(my_resource_path),
})
```

The target machine is the one active when the param is set or loaded:

```python
with machine_1:
    set_param({"file": Path(file_path)})  # file will be synced to machine_1
with machine_2:
    load_param({"config": Link.parse(config_link)})  # resources in config_link will be synced to machine_2
```

**Best practice:** set resources inside the private scope of the node that needs them. Even if two nodes use the same file, set it up in each:

```python
with machine_1:
    with node_1:
        set_param({"file": Path(file_path)})  # synced to the machine of node_1, that is, machine_1
```

Synchronization uses `rsync`, comparing files by size and modification time, so unchanged resources are skipped without reading them. Resources whose destination mirrors their source path (the usual `ros_home://resources/sync/...`) are sent to each machine in a single `rsync` call.

We warn when a synchronized resource uri is assigned to the private namespace of a node on a different machine, but we can't enforce this practice: `set_param` and `load_param` can also be used elsewhere, and checking would require looking into every included yaml file.

monoparam rewrites local file uris as `ros_home://<path relative to ROS_HOME>`. To use such a resource in a node, read the resolved uri from the parameter server and prepend `$ROS_HOME/` to the relative path. This needs manual decoding; third-party libraries such as rviz model markers can't understand it. The decoding is necessary because there is no universal path that works on every machine. `$ROS_HOME` is clearly the best place for runtime data, but its location depends on the runtime environment.
<!-- maybe under `/tmp`? -->

How uris are rewritten, and how the machine context travels with them, is described in [Monoparam: Resource](./monoparam.md#resource).


## Implementation notes

The following are technical details of the implementation. They rely on roslaunch internals and may not hold for every ROS version; monolaunch has only been tested on ROS Noetic.

**Variables, branches and loops** are all evaluated during the generation phase. Since the script is Python, the `arg` tag is rarely needed as a variable.

**Flattening.** The `param`/`remap`/`env`/`machine` tags apply to nodes and includes in odd ways. monolaunch collects them itself instead:

- All nodes and includes are flattened.
- `remap` and `env` apply directly to each node.
- Parameters are collected into one file.
- Machines are hoisted to the top level.

**Abusing `$(eval ...)`.** Complex work is done through `$(eval ...)`, which is possible because roslaunch fails to ban dunders and builtins (`/opt/ros/noetic/lib/python3/dist-packages/roslaunch/substitution_args.py`, lines 298 and 343). It is used for:

- `monoparam.to_resolved`: resolves the collected parameter file and returns the resolved file, which is loaded via `<rosparam>`. Arg evaluation happens before parameter loading; this should be fine. The checksums of its dependencies are recorded in the field `$monoparam_depends`; the arg `reuse_resolved` (set by `--reuse-resolved`) returns the previous file when they all match.
- `monoresource.sync`: synchronizes resources to each machine. Arg evaluation happens before nodes launch. The args `sync_skip` and `sync_compress` (set by `--skip-sync` and `--no-sync-compress`) are passed to it.
- **Getting the filename of the generated launch file.** roslaunch's substitution has a `dirname` function but no `filename` function, so we take the variable `filename` from the closure context of the `dirname` function. This breaks if that implementation changes.
- **Relaunching with roscore.** `$(eval ...)` calls `os.execv` to rerun roslaunch with the same command prefixed by `with_roscore.py --filename <filename>`. This is the absurd technique that lets the launch file start roscore. I checked the roslaunch source, and it should work for the latest ROS Noetic.

**Parameters embedded in XML.** To produce only one file, the collected parameters are embedded as plain text in the launch file. The yaml contains `!include`/`!merge`/`!resource` and must be resolved first, so it can't be loaded directly. It is put inside `<rosparam command="load" file="..." param="/">`; because the tag has a `file` attribute, the inner text is ignored by roslaunch. Since `with_roscore.py` and `monoparam.to_resolved` parse the original launch file, you **cannot** pipe the launch file in (`roslaunch ... - < xxx.launch`).

**Conditional errors.** An invalid `<node>` tag is used to raise errors:

```xml
<group if="$(eval ...)">
  <node error="..."/>
  <!-- fails with: RLException: <node> tag is missing required attribute: 'name'. Node xml is <node error="..."/> -->
</group>
```

This works because roslaunch only validates a tag after entering its branch.

**The `master` tag.** The auto-launch roscore mechanism borrows the abandoned `<master>` tag. roslaunch ignores it (technically, any unrecognized tag is ignored), and it only carries information for `with_roscore.py`.
