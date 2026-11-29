# 图像 IO、像素块与局部合成

本模块维护已归一化的原图坐标、磁盘像素块与显示代理。图像编辑使用原位深像素，预览可转换为用于显示的 8 位 PNG。

| 文件与入口 | 职责和参数 |
| --- | --- |
| `io.py: load(path, page, access="sequential")` | 读取文件并返回 libvips 图像、元数据和源指纹。 `page` 是从 0 开始的 TIFF 页；BMP 使用 Pillow 整图解码。 `public_info(meta)` 去掉内部元数据载荷。 |
| `io.py: import_blocks(image, meta, store, staged, task)` | 按条带解码为块，返回瓦片位置到块摘要的索引。 |
| `io.py: encode_pending(...)`、`save(...)` | 前者生成并重新验证临时图像，后者核对覆盖与源身份并在提交区间原子发布。主要参数为目标路径、质量、压缩、格式、元数据保留与覆盖。 |
| `storage.py: BlockStore(root, tile_size, budget, cache_budget, existing=False)` | 内容寻址、块大小和 LRU。 `put(pixels, staged)` 写新块，`read(version, box, cache=True)` 按坐标拼接，`discard(names)` 删除已确定无引用的块。预算使用字节。 |
| `pyramid.py: Pyramid(root, store, existing=False)` | `first_preview` 生成源预览，`build(version, level, col, row, task)` 获取指定瓦片，`preview` 组装缩略图。 |
| `tiles.py: tile(pyramid, version, params, task)` | 解析 `level/col/row` 后返回路径、层级、像素偏移和实际尺寸。 `x/y` 可作为请求中的列行别名。 |
| `region.py: parse_region(spec, width, height)` | 校验全图、矩形或多边形，返回具有 `bounds` 与 `points` 的 `Region`。 |
| `mask.py: intersection(first, second)`、`polygon_mask(points, box)` | 对齐边界盒，在局部窗口计算选区掩膜并包含多边形边界。 |
| `compositor.py: prepare/map_result/apply` | 提取选区与上下文、映射生成结果、按掩膜写块。可按上下文做 ECC 配准与颜色匹配。抠图写 Alpha。 |

`box` 统一为 `(x, y, width, height)`，原点左上。矩形按半开区间，宽高为正整数。多边形至少三个互异且非共线的顶点，顶点均位于原图范围内。 `full` 可省略区域对象。 `image.tileSize` 默认 512。预览约束 `maxWidth/maxHeight` 各为 1–4096。 `level=0` 等于原始分辨率，层级越高图像越小。

`snapshots.py` 保存不可变图像快照、调用方指定的恢复检查点和保存点。像素块按摘要共享，仅在无引用时回收。

`composition.contextPadding` 默认 16 px，`contextPaddingUnit` 可设为 `px` 或 `percent`，`featherRadius` 为 0–128，`alignment` 为 `auto/none`，`colorMatch` 为布尔值。 `preserveOutside` 必须为 true。合成时只写二值选区内权重为正的像素。格式、位深和覆盖规则见[使用指南](../../README.md#图像参数与示例)。
