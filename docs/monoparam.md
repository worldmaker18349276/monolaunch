# Monoparam

Configuration is stored and managed as yaml files. yaml is (almost) a human-readable format of JSON that also supports extensible tag semantics. monoparam adds three tags:

| Tag         | Purpose                                                                                      |
| ----------- | -------------------------------------------------------------------------------------------- |
| `!include`  | Include other yaml files, so configuration can be split across files.                        |
| `!merge`    | Overlay one structure on another instead of editing the original.                            |
| `!resource` | Mark a url as a resource so it can be rewritten and synchronized for remote machines.        |

For advice on how to structure your configuration with these tags, see [Guide](./guide.md). For how `get_value`/`load_param` use them, see [Monolaunch](./monolaunch.md#get_value).

- [Simple yaml](#simple-yaml)
- [Include](#include)
- [Merge](#merge)
- [Resource](#resource)
- [Schema](#schema)
- [Access](#access)


## Simple yaml

yaml is not just another format for JSON.

- JSON has no distinct integer type (numbers are floating point), and NaN and infinity are not allowed. Most JSON serializers do support distinct integers and JS-style nan/inf (nlohmann_json excepted). In yaml, nan and inf are written `.nan` and `.inf`.
- yaml allows map keys of any type.
- yaml allows object references through `&` and `*`, which even work for cyclic structures.

monoparam wants yaml only as another format for JSON. So we wrote a [custom serializer](../src/monolaunch/yaml_utils.py) that bans the unwanted constructs (non-string map keys, node references) and uses tags for the functionality we add (`!include`, `!merge`). On top of that, monoparam implements the more advanced resolving that is closely tied to monolaunch.


## Include

`!include` is followed by the path of the yaml file to include:

```yaml
# file: base.yaml
a: 1
b: 2
```
```yaml
# file: config.yaml
base: !include base.yaml
```

resolves to:

```yaml
base:
  a: 1
  b: 2
```

The path is absolute, or relative to the file that contains the statement. It can be followed by a JSON pointer:

```yaml
base: !include base.yaml#/key/2/item
```

### Symlinks

A relative path is resolved against the **target** of the including file's symlink, so you can safely symlink a file to any location. Suppose you have a global network setting:

```yaml
# file: network.yaml
local: !include local.yaml
worker1: !include worker1.yaml
worker2: !include worker2.yaml
```

and an application configuration that needs it:

```yaml
# file: src/my_package/config/setting.yaml
my_package:
  ...
network: !include network.yaml
```

You don't have to copy the network settings. Create a symlink next to `setting.yaml`:

```
# file: src/my_package/config/network.yaml (symlink)
../../../network.yaml
```

The resolver looks for `local.yaml`, `worker1.yaml` and `worker2.yaml` next to the real path of the symlink target (the root `network.yaml`), not under `src/my_package/config`.

### Recommended use

`!include` lets you manage configuration structurally. We recommend separating configuration by purpose, aggregating everything into one yaml file with `!include`, and letting the launch script accept only that file. The launch script then distributes each part to the private namespace of each node, and monolaunch resolves everything it redistributes into one yaml file.

See [Guide](./guide.md) for why, and for how to classify settings.


## Merge

`!merge` is followed by a sequence of objects to merge:

```yaml
config: !merge
  - timeout: 10
    retries: 3
  - timeout: 30
```

resolves to:

```yaml
config:
  timeout: 30
  retries: 3
```

Nested structures are merged in depth:

```yaml
config: !merge
  - optimizer:
      use_BA: false
      buffer_size: 10
    controller:
      timeout: 10
      retries: 3
  - optimizer:
      use_BA: true
    controller:
      timeout: 30
```

resolves to:

```yaml
config:
  optimizer:
    use_BA: true
    buffer_size: 10
  controller:
    timeout: 30
    retries: 3
```

### Rules

Let `<>` be the merge operator (later operand on the right):

| Left        | Right       | Result                                                                    |
| ----------- | ----------- | ------------------------------------------------------------------------- |
| `null`      | any `x`     | `x` (null behaves like an empty slot, in both directions)                 |
| scalar      | scalar      | the later one                                                             |
| map         | map         | union of keys, shared keys merged with `<>`                               |
| seq         | seq         | zip-longest with `<>` (think of a seq as a map with consecutive number keys) |
| non-null    | other non-null type | the later one                                                     |

`!merge` is for modifying or extending part of an existing configuration without touching the original file. Not every kind of modification can be expressed this way, but it is the best solution we have at present.

### Comparison with `rosparam load`

`rosparam load` also merges, but differently. `rosparam` cannot access a sequence by index, even if it contains more than scalars, and it treats a sequence as a scalar during a merge: it just replaces the whole sequence. For configuration, rosparam's sequence rule is arguably better, but `!merge` keeps the current rule because it is more symmetrical.

### Consequences

**Don't put different types into one field.** After merging it turns into garbage. Mimic a sum type with a product type:

```yaml
camera_type: "real"
real: {...}
virtual: null
```

**Variable-size sequences rarely make sense under index-wise merging.** The position of an element is meaningless in the following cases, but still changes the result.

*Sets of flags.*

```yaml
!merge
- flags: ["flag1", "flag2"]  # turn on flag1 and flag2
- flags: ["flag4"]           # turn on flag4
```

You might expect the union `["flag1", "flag2", "flag4"]` or the override `["flag4"]`, but you get `["flag4", "flag2"]`. An additive set cannot be expressed this way. (Under rosparam's rule an additive set is also impossible, but overriding the full set at least makes sense.) Use map keys as a set instead:

```yaml
!merge
- flag_set:
    flag1: true
    flag2: true
- flag_set:
    flag4: true
```

which resolves correctly to:

```yaml
flag_set:
  flag1: true
  flag2: true
  flag4: true
```

*Ordered sequences.*

```yaml
!merge
- stereo_depth:
    filter_order: ["decimate", "median", "bilateral"]
- stereo_depth:
    filter_order: ["bilateral", "decimate"]
```

Under rosparam's rule this would be fine. Under `!merge` the elements are merged by index, and if lengths vary, the final length can't be validated. Use a single string:

```yaml
!merge
- stereo_depth:
    filter_order: "decimate,median,bilateral"
- stereo_depth:
    filter_order: "bilateral,decimate"
```

*Collections of configs.* Suppose cameras are stored as a sequence:

```yaml
- fov: 60
  resolution: [640, 640]
  fps: 30
  type: "mono"
- fov: 57
  resolution: [320, 320]
  fps: 60
  type: "stereo"
```

With our rules you can't remove one camera, or replace both with a single camera. With rosparam's rules you couldn't override one property of one camera. Use a map keyed by name, so each camera can be addressed.

*Ambiguous vectors.*

```yaml
pose:
  position: [1.0, 2.0, 0.0]
  orientation: [-0.5, 0.5, -0.5, 0.5]
```

`orientation` is a quaternion, but is it `xyzw` or `wxyz`? Use named fields.

**Design principle: don't use sequences in configuration; use maps.** If you must use a sequence, include only scalars. The one real exception is matrices: nobody wants to write `{m00: 1, m01: 0, m10: 0, m11: 1}` instead of `[[1, 0], [0, 1]]`.


## Resource

`!resource` transfers a resource between nodes on different machines. It is followed by a string of one of these forms:

- `file://{path_to_resource}`
- `package://{pkg_name}/{path_to_resource}`
- `ros_home://{path_to_resource}`

| Scheme       | Meaning                                                              | Shareable across machines?                       |
| ------------ | -------------------------------------------------------------------- | ------------------------------------------------ |
| `file://`    | Path relative to the directory of the yaml file containing the term. | No, it is local.                                 |
| `package://` | Refers to the workspace overlay where the item is read.              | Yes, as long as the machines have the same overlay. |
| `ros_home://`| Refers to the ROS home of the runtime where the item is used.        | It is a runtime resource and must be prepared on that machine before each run. |

A resource uri must be transformed properly when it changes carrier, otherwise its meaning changes.

### Rewriting

The parameter resolver rewrites local `file://` uris to `ros_home://` uris and collects all synchronization tasks for `monoresource`. This means **the path you see in the launch script differs from the path the node sees**. With this mechanism, you reference local files as a `!resource` in your yaml, and any node on any machine can read the file via the resolved resource uri.

To get a single uri that works on every machine, you need a meaningful, generic prefix, and `$ROS_HOME` is the most suitable. Environment variables are not allowed in paths, because the meaning would depend on the runtime. `ros_home://` is a special case for `$ROS_HOME` that anyone can understand at a glance.

### Machine context

Local resources are synchronized to the machine that is active when they are loaded or set into monolaunch (see [Monolaunch: Resource](./monolaunch.md#resource)). Because synchronization tasks are built by the parameter resolver, that information must travel with the yaml. The context is attached to `!include` and `!resource` as a query string:

```yaml
file: !resource file://path/to/local.png?runtime_machine=machine://...
config: !include path/to/config.yaml#/sub/field?runtime_machine=machine://...
```

The query string holds everything needed for synchronization. Its syntax differs slightly from a standard url. The context is inherited while resolving inclusions, so every contained resource is synchronized to that machine. It exists only for the resolver and is removed after resolving.


## Schema

A yaml file can be annotated with a schema by adding `$schema: path/to/your.schema.json` at the root. An LSP should recognize it, though it probably can't understand the `!include`, `!merge` and `!resource` tags. For schema-based checking inside monolaunch, use `Link.with_schema` (see [Monolaunch: Link objects](./monolaunch.md#link-objects)).

### Supported subset of JSON schema

```
<schema>  = {                             // struct
              "type": "object",
              "properties": {
                (<string>: <schema>,)*
              }
            }
          | {                             // dict
              "type": "object",
              "additionalProperties": <schema>
            }
          | {                             // array
              "type": "array",
              "items": <schema>
            }
          | { "type": "null" }            // null
          | {                             // scalar
              "type": "boolean" | "integer" | "number" | "string"
            }
          | { "enum": [ (<scalar>,)* ] }  // enumerated values
          | { "const": <scalar> }         // constant values
          | { "anyOf": [ <schema> ] }     // wrap
          | { "$ref": <path> }            // ref
          | {}                            // any
```

Each `<schema>` (except `$ref`) can carry metadata:

```
<metadata>  = {
                ("description": <string>,)?
                ("oneOf": [ ({ "const": <json> },)* ],)?
                ("default": <json>,)?
                ("minimum": <number>,)?
                ("maximum": <number>,)?
              }
```

Notes:

- Struct and dict both describe maps, but a struct has a fixed set of keys. You cannot mix the two.
- `anyOf` allows exactly one case. It only wraps a schema so that metadata can be attached.

### Defaults

Fields may be absent from a yaml file. They are filled with default values, so you don't have to write down everything. This requires an explicit structure definition. Defaults are resolved by type:

| Schema type | Default                                              |
| ----------- | ---------------------------------------------------- |
| array       | `[]`                                                 |
| dict        | `{}`                                                 |
| struct      | `{ <key1>: <default of this field>, ... }`           |
| null        | `null`                                               |
| scalar      | the zero value of the type                           |
| enum        | the first value                                      |
| `anyOf` wrap | the default of the underlying type                  |
| `$ref`      | the default of the underlying type                   |
| any         | `null`                                               |

If the metadata defines a `default`, it takes precedence. Note that dict and struct are both encoded as maps but default differently.

As with merging, `null` is treated as an empty slot: a `null` annotated with a schema resolves to the corresponding default. For example, `{ x: 1.0, y: 2.0, z: null }` behaves like `{ x: 1.0, y: 2.0 }`, and resolves to `{ x: 1.0, y: 2.0, z: 0.0 }` for a point type.

### Why use a schema

ROS only provides unstructured parameter getters and setters. You can read any field as any type with an arbitrary default, anywhere, any time. That is flexible but terrible to manage: to find the full parameter list of a node you must search the whole codebase. The better way is to define the parameter types once, aggregate them into one parameter group at the node entry, and load it once, so all configuration errors surface early.

JSON schema brings the same benefits to the data format and the resolver. With a schema attached to a link, values are type-checked in `get_value` and `load_param`. Without one, you have to handle absence yourself and assign defaults, scattering parsing logic across the launch script. `with_schema` lets you declare the schema of the whole config file once and use it everywhere.

**Why not Python's static typing?** It is hard to integrate typing across multiple languages. With JSON schema, external types can be included dynamically from any language. There is also a second reason: I want to discourage full deserialization, since it greatly reduces the usefulness of `load_param`. Parsing the full configuration directly is easier:

```python
my_config = MyConfig.from_json(my_config_link)  # read data, statically type checked
set_param({
    "config": my_config.node_config,            # easier, statically type checked
})
load_param({
    "config": my_config_link / "node_config",   # relatively harder, dynamically type checked
})
```

but `load_param` is better for the future: don't resolve the config in the generation phase, include it, so you can change it before the launch phase. The ease of full deserialization is a trap here.


## Access

monoparam does not only serialize and deserialize yaml with custom tags; it can also **modify** them reflectively, which is much harder. This is needed to aggregate configuration for monolaunch. We can't embed the resolving logic into the pyyaml loader/dumper as `yaml_utils` does, because, for example, we have to remember which file each node of a resolved yaml came from, so that modifying that node is possible.

### Consistency with the node

One principle must hold: **`get_value` must act like the static parser inside the ROS node.** Parsers differ, especially in defaulting behavior. We use our own library `structmapper` for this. If the parameter `/camera_info/intrinsic/fx` reads 100.0 in the node, then `get_value("camera_config.yaml#/camera_info/intrinsic/fx")` in the launch script must also return 100.0. That includes the case where the value comes from defaulting. Defaulting may happen at any of `camera_config.yaml#`, `camera_config.yaml#/camera_info`, `camera_config.yaml#/camera_info/intrinsic` or `camera_config.yaml#/camera_info/intrinsic/fx`, and `get_value` must behave the same in all cases.

### Homomorphism rule

Accessing a value along two pointers must equal accessing it along the combined pointer. For example,

```python
get_value("camera_config.yaml#/camera_info")["intrinsic"]["fx"]
```

must equal

```python
get_value("camera_config.yaml#/camera_info/intrinsic/fx")
```
