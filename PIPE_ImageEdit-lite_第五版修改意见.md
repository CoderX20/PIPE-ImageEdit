# PIPE 与 ImageEdit-lite 修改意见（第五版）

> 2026-12-06｜Codex 实施任务书
> 基线：main 分支公开文档所载 PIPE V0.3.2、ImageEdit-lite V1.1.2（GUI 文档仍记载随包引擎 V0.3.1）。第五版是需求轮次，不指定发行版本。

## 1. 范围与优先级

| 编号 | 优先级 | 任务 | 归属 |
|---|---|---|---|
| R09 | P0 | 色彩调整下增加四种匹配算法，保留基础 RGB 增益 | PIPE、GUI |
| R10 | P0 | 参数配置、参考区域、选区保护及 AI 编辑文字提醒 | GUI、PIPE |
| R11 | P0 | 暗色照片、老照片、字画及扫描件色彩一致性回归 | 双端 |
| R12 | P1 | 传统工具 Select 改为可递归展开、可搜索的工具树 | GUI |
| R13 | P1 | 工具注册、动态参数面板及原有工具迁移 | GUI |

AI 生成区域常与周围存在亮度、色调断层。色彩调整必须由用户主动发起，属于传统工具；不得自动串入 AI 编辑任务。所有像素计算在 PIPE 完成。P0 独立可用后再交付 P1；不要因树改造延迟算法验收。保持单窗口、无图层、离线便携、现有任务取消和资源预算机制。不得新增模型、联网或外部插件系统。

## 2. 代码基线与实施前定位

已核对公开仓库 README、AGENTS.md、第四版任务书、PIPE README、GUI 实现版设计文档。GitHub 子目录/API 访问失败，容器无法解析 GitHub 域名并克隆；未核实具体源文件、类名或函数签名。下表目录为文档确认，新增文件名及示例类型为建议。Codex 必须先在本地确认真实调用链，不得平行重写已有模块。

| 已确认目录/文件 | 修改职责 |
|---|---|
| `PIPE/pipe_engine/algorithms/` | 现有传统算子注册、参数描述；建议新增 `color_matching.py` |
| `PIPE/pipe_engine/imaging/` | 复用选区掩膜、原始像素 ROI 读取、内侧羽化、分块回填；必要时补参考环带读取 |
| `PIPE/pipe_engine/core/` | 传统任务执行上下文、工作进程、版本提交、参考数据生命周期；仅按缺口修改 |
| `PIPE/pipe_engine/cli/`、`protocol/` | 接入已有 edit.list/describe/run、参数校验；避免另建协议 |
| `PIPE/tests/unit/`、`integration/` | 新增色彩算法与 CLI/JSONL 测试 |
| `ImageEdit-lite/src/ImageEditLite.App/` | 原传统工具选择控件、参数面板、AI 提示、工具树；建议新增 ToolRegistry、ToolTreeNode、TraditionalToolsView |
| `ImageEdit-lite/src/ImageEditLite.Core/` | 必要时扩充传统工具描述、参考数据句柄和版本关联 |
| `ImageEdit-lite/src/ImageEditLite.Infrastructure/` | 复用 JSONL 客户端；确有需要才补参考上下文契约映射 |
| `ImageEdit-lite/tests/` | xUnit、FakePipe、真实引擎集成 |
| `PIPE/README.md`、`PIPE/PIPE_技术设计.md`、`ImageEdit-lite/docs/ImageEdit-lite_功能与技术设计.md`、根 README | 同步实现说明 |

先读 AGENTS.md，检查工作树，保留用户未提交变更。执行：

```powershell
rg -n 'color_balance|edit\.run|edit\.describe|edit\.list|colorMatch' PIPE ImageEdit-lite/src
rg -n 'ComboBox|SelectedTool|传统工具|色彩平衡|色彩调整|锐化' ImageEdit-lite/src
rg -n 'contextPadding|featherRadius|alignment|preserveOutside|snapshot|versionId' PIPE/pipe_engine ImageEdit-lite/src
rg -n 'color_balance|sharpen|polygon|FakePipe' PIPE/tests ImageEdit-lite/tests
```

确认原 `color_balance` 注册函数、参数 schema、传统任务的 ROI/分块及事务写入路径；确认 AI 外扩生成图是否在任务完成后仍存在、是否经过配准、其坐标系和缓存清理策略；确认 GUI 实际历史版本所有权和当前版本标识。仓库文档对历史职责描述存在差异，本轮沿用实际实现，不迁移历史架构。实施报告须列出实际修改文件与函数。

## 3. R09：引擎算子与协议

现有 `color_balance` 使用 `red/green/blue` 增益（默认各 1），必须保持名称、范围及行为不变。现有 `edit run` 以 `operation` 选算法，以 `parameters` 传参。因此采用四个平级 operation，GUI 中归到同一色彩调整分类，不新建 `method` 顶层路由，不修改协议版本。

| operation（新增建议） | 显示名称 | 参数（建议初值） |
|---|---|---|
| `color_lab_match` | Lab 色彩空间匹配 | `lStrength=1,aStrength=1,bStrength=1` |
| `color_statistics_match` | 局部均值与标准差匹配 | `meanStrength=1,stdStrength=0.8,channelMode=rgb,maxGain=2` |
| `color_robust_linear` | 鲁棒线性色彩映射 | `outlierSigma=2.5,maxIterations=50,maxGain=2,channelMode=rgb` |
| `color_histogram_match` | 直方图匹配 | `bins=256,channelMode=l,matchStrength=1` |

新增 operation 名称可依本地注册命名规则调整，但双端、文档和测试必须统一。Lab 匹配在浮点 Lab 中做逐通道位置/尺度匹配；统计匹配默认 RGB（灰度单通道）并独立控制均值及尺度；二者共享核心计算而非重复实现。直方图默认仅亮度，彩色全通道可选；鲁棒映射仅接受可靠配对像素。

公共参数：`strength` [0,1] 默认 1；`referenceMode` 为 `surroundings` 或 `ai_context`；`referencePadding` 整数 1–512 默认 32（原图像素，仅外围模式）；`featherPixels` 整数 0–128 默认 8（选区内侧）；`maxGain` [1,4] 默认 2（Lab、统计、鲁棒）。通道强度、mean/std/matchStrength 均 [0,1]；outlierSigma [1,5]；maxIterations 整数 [1,100]；bins 为 64/128/256/512。所有数值检查有限性和类型，拒绝非法枚举、非整数及不适用参数；不得静默接受拼写错误。上述范围和默认值是实施初值，需经样本验证。

CLI 请求示例（沿用仓库现有字段，新增 operation/parameters）：

```json
{
  "input": "D:/work/edited.tif",
  "output": "D:/work/corrected.tif",
  "operation": "color_lab_match",
  "region": {"type":"rectangle","x":24,"y":16,"width":96,"height":64},
  "parameters": {
    "referenceMode":"surroundings","referencePadding":32,
    "lStrength":1,"aStrength":0.7,"bStrength":0.7,
    "maxGain":2,"strength":0.8,"featherPixels":8
  },
  "timeoutMs":30000
}
```

执行 `pipe edit run --request D:/work/edit.json --output-format jsonl`。常驻服务使用真实 `edit.run` 对应的 session/version 请求封装；不要直接假设 CLI 文件参数可照搬到会话协议。四种算子必须出现在 edit.list、edit.describe 与既有能力查询中，复用现有参数描述及校验设施。

## 4. 参考数据与选区处理

### 4.1 通用外围模式

以当前版本选区掩膜 M 为目标，按其外接框外扩 padding 并裁到图像边界；参考 R 为外扩框内且不属于 M 的有效像素，可进一步限定为距 M 不超过 padding 的环带。排除透明像素、无效值，使用确定性分层抽样（建议上限 65536）。统计目标优先使用选区内侧边界带；样本不足才使用整个 M，记录实际参考策略。外围与内侧内容可能不同，故这是启发式匹配，不声称对应像素关系。全图无外围参考时提示用户改用有效 AI 参考或基础调整；无有效样本不提交历史版本。

### 4.2 AI 上下文参考模式

原图外扩上下文 O 与生成结果经过原有回填坐标映射（若启用 ECC 则使用配准结果）后的 G，均取选区外有效交集，排除 warp 无效区域、透明像素和明显几何/语义变化样本。不可从已回填图的外围恢复 G：外围本来就保留原像素。鲁棒线性映射必须以这些真实对应样本拟合。其他算法也可用 O/G 的统计分布估计映射，再应用于当前目标区域。

若现有 AI 任务未保留 G，则在正常推理任务中仅保留有限的参考样本及其有效性信息（不执行校正）；建议生成一个工作区内临时 reference token，关联 session、源版本、AI 结果版本、选区和坐标变换。GUI 只传句柄，不传整图/Base64，不读写引擎内部缓存格式。引用仅在当前版本及选区与记录一致时启用；后续编辑使其失效，撤销到原 AI 结果版本时仅在数据仍有效才恢复。切换图像、关闭会话、缓存回收按既有机制释放。不要持有整张生成图或无限历史。若 ECC 未启用，仍须进行对应样本可靠性检查，不可靠则拒绝鲁棒拟合。

建议在已有任务结果元数据中添加可选 `colorReferenceId`，传统请求 `parameters.referenceId` 使用该句柄；这是待本地核实的新增契约。CLI 如无法复用会话句柄，应提供受验证的显式参考样本文件入口（本地、只读、尺寸有界、成对坐标/值校验），否则明确报告该模式仅支持会话；外围模式仍可独立运行。不得信任客户端路径用于任意缓存读取。传统匹配失败返回既有错误结构及可读原因，不能退化为未经授权的其他算法。

现有 AI `composition.colorMatch` 默认 false，保留历史协议兼容性；GUI 不新增此开关、不自动启用，并核实当前请求构造器未设为 true。不改变保真提示、ECC、羽化三个独立设置及原重试规则。

## 5. 算法实现参考（Python）

以下为纯计算核心示例，非仓库现成函数。在本地适配实际注册器和任务接口。内部使用 float32/float64；归一化输入 [0,1]，统计在相应工作空间计算。Lab 使用 OpenCV float RGB→Lab（L 0–100，a/b 有符号），勿混用 uint8 Lab 偏移编码。灰度图不引入色彩；RGBA 原 Alpha 原样保留。ICC/位深/方向沿用既有 IO 策略，不能将 16 位输入降成 8 位。存在特殊 ICC 时沿用引擎色彩管理能力并记录限制。

```python
import numpy as np
import cv2


def moments_map(src, ref, mean_strength=1., std_strength=1., max_gain=2., eps=1e-6):
    # NxC 有限有效样本；调用方验证样本量和通道一致性
    ms, mr = src.mean(0), ref.mean(0)
    ss, sr = src.std(0), ref.std(0)
    ratio = np.divide(sr, ss, out=np.ones_like(ss), where=ss > eps)
    ratio = np.clip(ratio, 1/max_gain, max_gain)
    gain = 1 + std_strength * (ratio - 1)
    bias = ms + mean_strength * (mr-ms) - gain*ms
    return gain, bias


def lab_match(rgb, source_samples, reference_samples, strengths, max_gain):
    # float RGB；样本为 Nx3，已有采样策略
    def lab(x):
        return cv2.cvtColor(x.reshape(-1,1,3).astype(np.float32), cv2.COLOR_RGB2LAB).reshape(-1,3)
    s, r = lab(source_samples), lab(reference_samples)
    g,b = moments_map(s,r,max_gain=max_gain,eps=1e-3)
    work = cv2.cvtColor(rgb.astype(np.float32),cv2.COLOR_RGB2LAB)
    fixed = work + np.asarray(strengths)*(work*g+b-work)
    fixed[...,0] = np.clip(fixed[...,0],0,100)
    return cv2.cvtColor(fixed.astype(np.float32),cv2.COLOR_LAB2RGB)


def robust_channel(x, y, sigma=2.5, iterations=50, max_gain=2.):
    # x=生成参考通道，y=原始参考通道；已对齐且范围 [0,1]
    x,y = np.asarray(x,dtype=float),np.asarray(y,dtype=float)
    ok = np.isfinite(x)&np.isfinite(y)
    if ok.sum()<64: raise ValueError('insufficient paired samples')
    x,y=x[ok],y[ok]
    if np.std(x)<1e-4:
        # 低纹理条件无法估计增益，使用鲁棒偏移
        return 1., float(np.median(y-x))
    a,b=1.,float(np.median(y-x))
    for _ in range(iterations):
        residual=y-(a*x+b)
        center=np.median(residual)
        scale=max(1.4826*np.median(np.abs(residual-center)),1e-4)
        keep=np.abs(residual-center)<=sigma*scale
        if keep.sum()<64 or keep.mean()<0.5 or np.std(x[keep])<1e-4:
            raise ValueError('unreliable paired samples')
        na=np.cov(x[keep],y[keep],ddof=0)[0,1]/np.var(x[keep])
        na=float(np.clip(na,1/max_gain,max_gain))
        nb=float(np.median(y[keep]-na*x[keep]))
        if abs(na-a)+abs(nb-b)<1e-5: a,b=na,nb; break
        a,b=na,nb
    return a,b


def histogram_lut(src, ref, bins=256):
    # 单通道归一化 [0,1]，使用统一 bin 边界
    edges=np.linspace(0,1,bins+1)
    hs,_=np.histogram(src,bins=edges); hr,_=np.histogram(ref,bins=edges)
    if min(hs.sum(),hr.sum())<64: raise ValueError('insufficient samples')
    centers=(edges[:-1]+edges[1:])/2
    # 去掉空 bin，避免重复 CDF 横坐标
    ks,kr=hs>0,hr>0
    qs=(np.cumsum(hs)-hs/2)/hs.sum()
    qr=(np.cumsum(hr)-hr/2)/hr.sum()
    if ks.sum()<2 or kr.sum()<2: raise ValueError('degenerate histogram')
    mapped=np.interp(qs[ks],qr[kr],centers[kr])
    return centers[ks],mapped  # np.interp(pixel, *lut)
```

实施时补充鲁棒拟合的最终残差、内点率、对应像素空间覆盖及相关性检查；低方差偏移分支同样需检查残差与空间覆盖；限幅不能掩盖负相关或坏配准。建议低纹理只做亮度偏移并提示。对直方图匹配限制极端映射、检查退化分布；不要将纯纸底强行匹配为墨迹。对所有算法计算前后参考差异和裁剪像素比例，若参考误差明显增大或大量像素饱和则拒绝或警告，不自动提交替代算法。参数阈值集中定义并由测试校准。

### 5.1 羽化与提交

在原图坐标生成布尔掩膜 M；距离变换前补零边框或使用足够 halo，分块时必须考虑全局选区边缘，不能按每块边缘羽化。alpha = strength × min(1, distance_inside/featherPixels)，半径 0 时 alpha = strength；M 外 alpha 恒为 0。小选区内羽化可能覆盖全部区域，提示或允许用户设 0。保留原位深、原通道数；量化后仅写 M 内像素。

```python
# original / corrected 已为同一原始坐标 ROI 的归一化像素
# mask 是布尔掩膜，dist 由全局掩膜或有 halo 的距离变换提供
alpha = np.where(mask, strength if feather == 0 else
                 strength*np.minimum(dist/feather,1.), 0.)
if original.ndim == 3: alpha=alpha[...,None]
blended = original + alpha*(corrected-original)
# quantize 按原 uint8/uint16 等格式量化；Alpha 不参与
out = original_native.copy()
out[mask] = quantize(np.clip(blended,0,1))[mask]
```

strength=0 直接返回原像素，不经色彩空间往返。全部算法以有限样本全局拟合一次，按 ROI 瓦片应用相同映射，避免瓦片色差；不可为 200 MB 图像分配多个整图 float64 副本。复用预算、取消、事务和预览机制，失败/取消不产生新版本；完成只产生一次正常传统编辑提交。无损快照中选区外逐像素相同，JPEG 导出重编码不作为逐像素验收依据。

## 6. R10：GUI 色彩调整及 AI 提示（P0）

原色彩平衡入口改显示为“色彩调整”，其基础子项仍调用 color_balance。P0 可先在现有传统工具面板内用二级算法选择完成交付；P1 完成后由树的叶节点直接选择算法，移除重复的下拉框。每个算法展示说明、参数、单位、范围、默认值及恢复默认按钮。公共参数仅在匹配类算法展示；鲁棒算法默认且仅允许 ai_context，无有效句柄时禁用执行并说明原因。不要将引擎返回的原始 JSON 直接显示给用户。已有 edit.describe/schema 可作为参数验证和能力依据，中文名称及控件映射由 GUI 注册表提供。未知或旧引擎不支持的算子禁用/隐藏并提示版本不兼容，基础工具正常可用。

参数采用百分比显示，发送时转换至 [0,1]；输入错误时禁用执行，不用默认值掩盖错误。参考距离及羽化均按原图像素，而非屏幕缩放像素。沿用现有执行、进度、取消、预览刷新、撤销重做，切换工具不执行算法。若已有非提交预览机制则复用；不为本轮另建复杂预览事务。

AI 面板在现有参数/执行按钮附近增加一条可换行的静态说明：

> 若生成区域与原图存在明显亮度或色彩差异，可使用传统工具 → 色彩调整中的匹配算法进行校正。

不增加自动执行、自动跳转、额外弹窗或 AI 色彩校正开关。

## 7. R12/R13：传统工具树（P1）

右侧传统工具区域采用纵向 Grid：搜索框（Auto）、树（*）、GridSplitter（固定高度）、参数面板（*）、原执行区域（Auto）。不改变中央画布、左侧选区、AI 页和底部任务区。树支持任意深度，不以两个层级写死。初始分类示意（完整迁移以实际 edit.list 与现有工具为准）：

```text
搜索工具名称…
▾ 色彩调整
    基础色彩调整
    Lab 色彩空间匹配
    局部均值与标准差匹配
    鲁棒线性色彩映射
    直方图匹配
▸ 图像增强
    锐化 / 对比度调整
▸ 图像降噪
    图像去噪
▸ 几何处理
    裁剪
▸ 其他处理
    马赛克
```

分类只展开/折叠；叶节点单击加载对应参数面板，不执行。支持名称、英文名和关键词的大小写无关子串匹配；匹配父分类时展示完整子树，匹配叶节点时保留祖先并自动展开。搜索前保存展开 ID 集合，搜索期间使用独立投影，清空后恢复原集合。空结果提示，不暗中选中其他工具；若当前工具被搜索隐藏，保留参数草稿但明确标注当前选择，禁止在无可见选中叶节点时误执行。切换工具保留会话内参数，参考句柄与版本状态必须实时校验，不随草稿永久缓存。支持键盘导航、独立滚动、长文本 Tooltip、高 DPI。忙碌期间沿用现有任务门控，防重复提交。

### 7.1 C# 注册与过滤示例

以下为建议新增的类型，复用实际 MVVM 基类和通知实现；不得引入新 UI 框架。注册表存放稳定 ID、operation、分类路径、显示名、关键词与参数工厂；引擎 schema 仍为算法能力及校验权威。新增算子通过注册即可进入树，不改主窗口的 switch 链。

```csharp
public sealed record ToolDescriptor(
    string Id, string Operation, string DisplayName,
    string EnglishName, string[] CategoryPath, string[] Keywords,
    Func<object> CreateParameters);

// 工厂应返回实际参数 VM，包含验证及现有请求参数转换接口
var lab = new ToolDescriptor("color.lab", "color_lab_match",
    "Lab 色彩空间匹配", "Lab Color Matching", ["色彩调整"],
    ["亮度", "色偏", "老照片"], () => new LabMatchingViewModel());
```

```csharp
// ToolTreeNode 为建议类型；Children 为可绑定集合，IsExpanded/IsSelected
// 应实现 INotifyPropertyChanged；Id 对分类使用完整路径，对叶使用稳定工具 ID。
// 搜索生成视图投影，不修改原始树或复制参数 VM。
ToolTreeNode? Filter(ToolTreeNode node, string query, bool ancestorMatched = false)
{
    bool match = ancestorMatched || node.SearchText.Contains(query,
        StringComparison.OrdinalIgnoreCase);
    if (node.Tool is not null)
        return match ? node.CopyForDisplay() : null;
    var children = node.Children.Select(c => Filter(c, query, match))
        .OfType<ToolTreeNode>().ToList();
    if (!match && children.Count == 0) return null;
    var copy = node.CopyForDisplay(children);
    copy.IsExpanded = true;
    return copy;
}
```

`CopyForDisplay` 仅复制树展示状态，叶节点仍引用相同 descriptor；参数 VM 由稳定 ID 查找，搜索前后的选择也通过 ID 恢复。搜索框为空时直接还原原始树及展开状态。树生成时按 CategoryPath 逐级查找/创建分类，检测重复 ID；工具顺序稳定。分类节点不允许执行；参数工厂失败、能力缺失时显示可读错误。执行前快照参数、选区、版本及 operation，调用现有传统工具命令，不从显示文本推导 operation。

### 7.2 WPF XAML 示例

建议在现有右侧传统工具容器中替换控件；若主窗口过大，可抽取 TraditionalToolsView.xaml。绑定名为示例，以本地代码为准。选中项通过 SelectedItemChanged 转发给 VM，避免绑定 WPF TreeView 只读 SelectedItem。

```xml
<Grid>
  <Grid.RowDefinitions>
    <RowDefinition Height="Auto"/>
    <RowDefinition Height="*" MinHeight="100"/>
    <RowDefinition Height="5"/>
    <RowDefinition Height="*" MinHeight="100"/>
    <RowDefinition Height="Auto"/>
  </Grid.RowDefinitions>
  <TextBox Text="{Binding SearchText, UpdateSourceTrigger=PropertyChanged, Delay=150}"
           ToolTip="搜索工具名称或关键词"/>
  <TreeView Grid.Row="1" ItemsSource="{Binding VisibleRoots}"
            SelectedItemChanged="ToolTree_SelectedItemChanged"
            ScrollViewer.VerticalScrollBarVisibility="Auto">
    <TreeView.ItemContainerStyle>
      <Style TargetType="TreeViewItem">
        <Setter Property="IsExpanded" Value="{Binding IsExpanded, Mode=TwoWay}"/>
        <Setter Property="IsSelected" Value="{Binding IsSelected, Mode=TwoWay}"/>
      </Style>
    </TreeView.ItemContainerStyle>
    <TreeView.ItemTemplate>
      <HierarchicalDataTemplate ItemsSource="{Binding Children}">
        <TextBlock Text="{Binding DisplayName}" ToolTip="{Binding Description}"/>
      </HierarchicalDataTemplate>
    </TreeView.ItemTemplate>
  </TreeView>
  <GridSplitter Grid.Row="2" HorizontalAlignment="Stretch"
                VerticalAlignment="Stretch" ResizeDirection="Rows"
                ResizeBehavior="PreviousAndNext"/>
  <ScrollViewer Grid.Row="3" VerticalScrollBarVisibility="Auto">
    <ContentControl Content="{Binding CurrentParameterViewModel}"/>
  </ScrollViewer>
  <Button Grid.Row="4" Content="执行" Command="{Binding ExecuteToolCommand}"/>
</Grid>
```

参数面板按 VM 类型提供 DataTemplate，例如 `<DataTemplate DataType="{x:Type vm:LabMatchingViewModel}"><views:LabMatchingView/></DataTemplate>`；优先复用原参数控件及绑定逻辑。SelectedItemChanged 只调用 VM 的 SelectNode；分类选择清除执行目标但可保留草稿。若实际架构是 code-behind，不强制整个工程 MVVM 化，只抽取本轮工具模块。不要使用嵌套无限高度 ScrollViewer 导致树失去滚动限制。清除搜索、无匹配提示及全部展开/折叠可通过轻量命令实现。

## 8. 回归测试与验收

| ID | 场景 | 必须通过 |
|---|---|---|
| T5-01 | 原 color_balance、锐化等传统调用 | CLI/GUI 旧参数行为不变 |
| T5-02 | 合成图已知亮度增益及偏移 | 四种算法各有确定性样例；匹配后边界差异降低 |
| T5-03 | 暗色照片、泛黄纸张、水墨字画、老照片 | 独立执行后无新增明显断层；保存对照图并记录评价 |
| T5-04 | 矩形、多边形、贴边选区 | 掩膜外无损像素完全相同；无越界 |
| T5-05 | 灰度、RGB、RGBA、8/16 位 | 位深及通道保持、Alpha 不变、无异常色偏 |
| T5-06 | strength=0、通道强度=0、羽化=0 | 零强度不改变像素；单通道关闭不发生该通道主动映射；零羽化无边缘混合 |
| T5-07 | 全图、极小选区、纯色、透明、非法参数 | 可读提示或安全跳过，无 NaN、无错误提交 |
| T5-08 | 配对样本含离群点、坏配准 | 鲁棒映射恢复已知变换；不可靠参考拒绝 |
| T5-09 | AI 编辑后参考句柄有效/过期、撤销、切图、清缓存 | 严格关联版本及选区，无跨会话读取，无无限缓存 |
| T5-10 | AI 编辑独立性 | 未自动调用色彩校正；提示存在；原保真/ECC/羽化及重试不变 |
| T5-11 | 200 MB 级扫描图、任务取消/预算超限 | 分块一致、无瓦片接缝；原版本完整，缓存可回收 |
| T5-12 | edit.list/describe/run、JSONL 与 FakePipe | 四算子注册、schema 和请求真实一致；旧引擎兼容门控 |
| T5-13 | 树展开/折叠、三层以上类别、中文/英文/关键词搜索 | 祖先可见、无结果提示，清空恢复展开状态 |
| T5-14 | 选工具/分类、搜索隐藏选中项、切换参数 | 不误执行，草稿保留，参数面板正确 |
| T5-15 | 忙碌/取消/撤销重做、窗口缩放及 DPI | 无重复提交、无界面阻塞，100/150/200% DPI 可用 |

合成测试建议记录校正前后边界配对 MAE、Lab 色差（可用 ΔE76 作内部指标）、亮度误差、裁剪比例、内点率。已知变换样本无噪声、未饱和情况下，鲁棒拟合恢复增益和偏移误差建议小于 0.02，具体阈值按样本和位深固定在测试中；真实图像不以单一统计阈值替代人工观察。不能用与训练拟合完全相同的像素作为唯一验收样本，留出参考样本用于验证。使用公开或合成测试图，用户原始资料不进仓库。

```powershell
Push-Location PIPE
try {
  & .\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -q tests/unit tests/integration
} finally { Pop-Location }
Push-Location ImageEdit-lite
try { & .\scripts\build.ps1 -Test } finally { Pop-Location }
```

测试命令按本地环境调整；Windows GUI 烟雾测试沿用仓库 `--smoke <图像>`。P0 传统测试不需加载 AI 模型，参考样本可由确定性模拟后端构造；真实 AI 回归如需模型，使用根 models 目录现有权重，不下载。记录命令、通过/失败数、未运行理由和人工验收截图。不得声称未运行的测试通过。

## 9. 实施顺序与交付

1. 核对本地源码、现有注册/schema、传统任务执行及参考缓存生命周期，记录实际文件。
2. P0：实现参考采样、四个算法、掩膜/羽化/分块适配，注册并通过 Python 测试；保留 color_balance。
3. P0：实现 GUI 二级色彩选择、参数绑定、参考门控和 AI 提示；FakePipe/真实引擎测试，完成 P0 独立提交或差异记录。
4. P1：建立工具注册与递归树，迁移所有传统工具，替换原一级 Select，复用 P0 参数面板；完成搜索和交互测试。
5. 同步子工程实现版文档、根 README 和 CLI 示例；不修改历史轮次文档。输出实际修改文件/接口、算法选择及阈值、测试结果、截图、限制和剩余问题。

本轮仅实施上述范围，不自动修改发行版本号、打包、删除旧发行包、推送或升级依赖。若后续获准发布，必须核对 GUI staging 实际引用的新引擎版本，避免继续携带旧 PIPE；遵循 AGENTS.md。P0 若受 AI 参考数据接口缺口阻塞，先完成外围模式、基础调整兼容及其测试，但不能将无法执行的鲁棒算法标记为完成；在报告中指出缺口并完成最小兼容补充或列明未完成原因。

开发完成后打包引擎和ImageEdit-lite，分别为V0.3.3和V1.1.3。

## 10. 依据及待确认决策

- https://github.com/CoderX20/PIPE-ImageEdit （main，根 README、AGENTS.md）
- https://github.com/CoderX20/PIPE-ImageEdit/blob/main/PIPE/README.md （传统 operation/parameters、选区、AI colorMatch）
- `ImageEdit-lite/docs/ImageEdit-lite_功能与技术设计.md`（V1.1.2 实现版）
- `PIPE_ImageEdit-lite_第四版修改意见.md`（任务书格式及约束）

本方案明确区分用户确认需求与实施建议：四算法、传统归类、AI 文字提示为 P0，树及名称搜索为 P1；operation 标识、参考 token、参数初值、搜索关键词、内侧羽化与分类名为技术实施建议。实际源码未获取，示例未经执行或编译，必须由 Codex 本地适配和验证。若实际代码存在更直接的等价机制，优先复用并记录差异，而非生搬示例。
