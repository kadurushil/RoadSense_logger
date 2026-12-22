package com.bajajauto.roadsense.ui.custom

import org.json.JSONArray
import org.json.JSONObject

/**
 * Zero-dependency `org.json` serializer/deserializer for Custom Cockpit layouts (Plan #138).
 * Guarantees built-in presets always exist and recovers gracefully from corrupt JSON.
 */
object CustomLayoutJson {
    private const val SCHEMA_VERSION = 1

    fun encodePresets(presets: List<CustomLayoutPreset>): String {
        val rootObj = JSONObject()
        rootObj.put("schemaVersion", SCHEMA_VERSION)
        val arr = JSONArray()
        for (preset in presets) {
            val obj = JSONObject()
            obj.put("id", preset.id)
            obj.put("name", preset.name)
            obj.put("isBuiltIn", preset.isBuiltIn)
            obj.put("root", encodeNode(preset.root))
            arr.put(obj)
        }
        rootObj.put("presets", arr)
        return rootObj.toString()
    }

    fun decodePresets(raw: String?): List<CustomLayoutPreset> {
        val defaultBuiltIns = DefaultCustomLayouts.builtIns
        if (raw.isNullOrBlank()) return defaultBuiltIns

        val decodedById = linkedMapOf<String, CustomLayoutPreset>()
        val customPresets = mutableListOf<CustomLayoutPreset>()
        try {
            val rootObj = JSONObject(raw)
            val arr = rootObj.optJSONArray("presets") ?: return defaultBuiltIns
            for (i in 0 until arr.length()) {
                val obj = arr.optJSONObject(i) ?: continue
                val id = obj.optString("id").trim()
                val name = obj.optString("name").trim()
                val nodeObj = obj.optJSONObject("root") ?: continue
                if (id.isEmpty() || name.isEmpty()) continue
                val node = decodeNode(nodeObj) ?: continue
                val isBuiltIn = obj.optBoolean("isBuiltIn", DefaultCustomLayouts.builtInById(id) != null)
                val preset = CustomLayoutPreset(
                    id = id,
                    name = name,
                    root = sanitizeNode(node),
                    isBuiltIn = isBuiltIn
                )
                if (DefaultCustomLayouts.builtInById(id) != null) {
                    decodedById[id] = preset
                } else {
                    customPresets.add(preset)
                }
            }
        } catch (_: Exception) {
            return defaultBuiltIns
        }

        val merged = mutableListOf<CustomLayoutPreset>()
        for (builtIn in defaultBuiltIns) {
            merged.add(decodedById[builtIn.id] ?: builtIn)
        }
        merged.addAll(customPresets)
        return merged
    }

    private fun encodeNode(node: CustomLayoutNode): JSONObject = when (node) {
        is CustomLayoutNode.Leaf -> JSONObject().apply {
            put("kind", "leaf")
            put("id", node.id)
            put("panelType", node.panelType.name)
        }
        is CustomLayoutNode.Split -> JSONObject().apply {
            put("kind", "split")
            put("id", node.id)
            put("direction", node.direction.name)
            put("ratio", CustomLayoutTreeOps.clampRatio(node.ratio).toDouble())
            put("first", encodeNode(node.first))
            put("second", encodeNode(node.second))
        }
    }

    private fun decodeNode(obj: JSONObject): CustomLayoutNode? {
        val kind = obj.optString("kind")
        val id = obj.optString("id").trim()
        if (id.isEmpty()) return null
        return when (kind) {
            "leaf" -> {
                val panelType = CustomPanelType.fromNameOrEmpty(obj.optString("panelType"))
                CustomLayoutNode.Leaf(id = id, panelType = panelType)
            }
            "split" -> {
                val dir = try {
                    SplitDirection.valueOf(obj.optString("direction"))
                } catch (_: Exception) {
                    SplitDirection.HORIZONTAL
                }
                val ratio = CustomLayoutTreeOps.clampRatio(obj.optDouble("ratio", 0.5).toFloat())
                val first = obj.optJSONObject("first")?.let(::decodeNode) ?: return null
                val second = obj.optJSONObject("second")?.let(::decodeNode) ?: return null
                CustomLayoutNode.Split(
                    id = id,
                    direction = dir,
                    ratio = ratio,
                    first = first,
                    second = second
                )
            }
            else -> null
        }
    }

    /** Deduplicates any hardware singletons accidentally persisted in hand-edited JSON. */
    private fun sanitizeNode(node: CustomLayoutNode): CustomLayoutNode {
        val seenSingletons = mutableSetOf<CustomPanelType>()
        fun clean(n: CustomLayoutNode): CustomLayoutNode = when (n) {
            is CustomLayoutNode.Leaf -> {
                val p = n.panelType
                if (p.isHardwareSingleton && !seenSingletons.add(p)) {
                    n.copy(panelType = CustomPanelType.EMPTY)
                } else {
                    n
                }
            }
            is CustomLayoutNode.Split -> n.copy(
                ratio = CustomLayoutTreeOps.clampRatio(n.ratio),
                first = clean(n.first),
                second = clean(n.second)
            )
        }
        return clean(node)
    }
}
