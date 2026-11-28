# Why monolaunch

## Launch files are simple on purpose

A launch file is a simple, direct and explicit way to manage nodes. It is barely programmable and only supports simple branches and simple Python expression evaluation. The benefit is clarity and simplicity, but that is not enough for increasingly complex tasks.

ROS 2 provides a Python launch library (and seems to treat it as the default). It can construct the launch process directly, but it loses the simplicity and the process becomes unclear. There is nothing in the middle, so migrating from a simple launch file to a complex launch library is hard.

## Pushing launch files to their limit

To keep up with growing complexity, I pushed the programmability of launch files as far as it goes. A launch file only allows simple Python expression evaluation, where `__` is banned and `globals()` is deleted. In most cases it is still possible to squeeze the logic into one line, and the guard against `__` is easy to bypass: write the expression in another `arg` tag, so that `__import__` is reachable.

```xml
<arg name="print_argv_expr" default="print(__import__('sys').argv)"/>
<arg name="print_argv" default="$(eval eval(print_argv_expr))"/>
```

(Deleting `globals()` is completely useless, by the way.)

With this trick you can even do for-loop-like operations, for example remapping a variable number of topics:

```xml
<arg name="remap_args" default="$(eval ' '.join(
    f'~input_{i}/image_raw:={topic}'
    for i, topic in enumerate(topics.split(','))
))"/>
<node ... args="$(arg remap_args)"/>
```

## yaml cannot reach the control flow

The normal ways to affect the control flow of a launch file are environment variables and command arguments. yaml files are not among them, even though yaml files are heavily used to control the behavior of nodes.

Sometimes environment variables and arguments are needed to control nodes (for example `ROSCONSOLE_CONFIG_FILE`, or the `static_transform_publisher` node). Environment variables and arguments can flow into rosparam, but yaml files cannot be loaded into environment variables and arguments. So I abuse `eval` again:

```xml
<arg name="config_expr" default="__import__('yaml').safe_load(open(config))"/>
<arg name="frame_id" default="$(eval eval(config_expr).get('frame_id', 'base_link'))"/>
```

Even so, additional scripts are sometimes needed to generate the matching environment variables and yaml files. Every time the related logic changes, I have to search several files and confirm which statement to adjust. The separation of logic causes a strong, inevitable coupling across different languages.

## The design

The abuse of syntax and the separation of logic show that launching nodes is not fundamentally simple. It shouldn't be crammed into a non-programmable language, so I made monolaunch.

Making the launch file itself programmable would lose clarity. To get both simplicity and clarity, monolaunch only *generates* a launch file and leaves launching nodes to roslaunch. The structure is the same as roslaunch, and almost every tag has a matching function. Since Python is programmable, you no longer need to worry about how to express complicated logic. Keeping the launch clear is now your responsibility.

The central idea is to manage launch and configuration in **one** file. "One file" means that all related material is linked through it, and every piece lives in its proper place:

- All launch logic is written in Python.
- All configuration can be put into yaml files.
- Network settings can be separated from normal configuration, which is safest.
- All resources can be managed in a local place.

In short, monolaunch is pythonic: there should be one, and preferably only one, obvious way to do it.

We also fix some odd behaviors of param/remap/machine, and add functionality such as launch prefixes written in Python, native-like logger settings, remote network setup and remote roscore launch. See [Monolaunch](./monolaunch.md) for details.