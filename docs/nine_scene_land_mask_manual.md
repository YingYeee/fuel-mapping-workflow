# 九景陆地掩膜：本人分阶段运行说明

> 当前续跑和磁盘清理见[九景处理的两种节省磁盘方式](nine_scene_storage_modes.md)。九景正式运行已完成验收。下方保留 2026-10-14 的准备说明。

准备日期：2026-10-14。正式九景处理尚未启动；本次仅做合成小数据测试、现有 smoke 数据全流程和单景海岸小窗口检查。四景/七景正式成果及 Report 保留。

## 1. 本次配置和范围

- 正式实现：`fuel-mapping-workflow`。
- 项目配置：`configs/nine_scenes_land.yml`。
- 科学参数：`configs/nine_scenes_land_preprocessing.yml`。
- 独立输出根目录：`data/runs/nine_scenes_land_20261014/`；本次只预建 logs 并保存 dry-run。
- 边界：`data/raw/vector/boundaries/sardinia_admin_istat_2026.gpkg` 的 `sardinia_region` 层。
- 当前应发现9景、8个日期：6月26、28（两景）、29日，7月1、3、4、6、8日。
- 使用完整场景进行前处理；特征在完整合成网格的有效陆地内计算，不以 Nuoro 小 AOI 裁剪。
- `min_observations=2`：每个源波段至少两个有效日期；同日两景不算两个日期。
- GLCM 11×11，SCGD 5×5，16灰度级，陆地有效像元 NIR 2%—98%分位数。

正式原始订单目录未来若再加入影像，runner 会发现更多场景。因此每次先核对 dry-run 的9个 scene ID；目录名不冻结输入集合。

## 2. 掩膜的实际行为

质量掩膜 → 地形校正 → 同日镶嵌 → 时间合成 → **陆地有效性约束 → NIR量化 → 指数与纹理**。

陆地条件和源波段有效性、最低日期条件同时生效。自动分位数与带 halo 的特征瓦片使用同一条件；手动指定 `--nir-lower/--nir-upper` 时也应用掩膜。陆地外六个派生特征为 NoData；14波段 VRT 的共同掩膜排除陆地外和不完整纹理窗口。读取 VRT 必须使用有效掩膜（例如 rasterio `masked=True`）；未掩膜读取源光谱数值不代表该处是有效特征。

不改写合成反射率或 observation_count：海面被排除是目标范围限制，不等于没有观测。

边界一次重投影到合成网格的米制投影坐标系，按瓦片窗口栅格化，像元中心规则 `all_touched=False`。栅格外为 False。没有额外创建整幅反射率副本。多边形空间索引和局部裁切减少重复几何处理。

`--processing-window` 只限定统计与输出范围；纹理允许使用窗口外、但仍在输入影像与陆地内的 halo。海陆边界是真正有效性边界。11×11纹理在海岸内侧约5像元范围内可能无效，这是预期行为。

未传 `--land-mask` 的旧配置保留原行为；**本次运行必须使用 nine_scenes_land.yml**，普通 project.yml 不会自动启用掩膜。

## 3. 是否简化、是否内缩

默认：

```yaml
feature_extraction:
  land_mask_layer: sardinia_region
  land_mask_buffer_m: 0.0
  land_mask_simplify_m: 0.0
```

- 正数 `land_mask_buffer_m` 表示**向陆地内部缩进**的米数，例如6代表两个3米像元。它会损失真实沿岸陆地，也会收缩小岛、扩大已有孔洞，不能保证消除所有海水或内陆水体。
- 正数 `land_mask_simplify_m` 表示米制简化容差。拓扑保持简化后与原始陆地求交，确保不因简化把新海域纳入；再执行内缩。简化可能减少陆地，未必更快，应实测后再启用。
- 原始边界约13.6万顶点，目前小窗口检查未显示必须简化；保持0。
- 不将低反射率直接作为正式水体掩膜，避免误删阴影或其他暗陆地。

对指定原始景 `20260628_101103_02_2571` 的一个1024×1024窗口，先应用UDM2清晰像元条件，得到如下局部诊断（不是九景合成结果）：

|内缩|陆地有效像元|低NIR且负NDVI的筛查像元|相对原始掩膜排除面积|NIR P02 / P98|
|---|---:|---:|---:|---|
|0 m|545029|3|0 km²|0.2221 / 0.3596|
|6 m|541713|0|0.029844 km²|0.2251 / 0.3593|
|15 m|536960|0|0.072621 km²|0.226818 / 0.3580|
|30 m|529967|0|0.135558 km²|0.2281 / 0.3561|

同一窗口不加陆地掩膜时 P02 / P98 = 0.0059 / 0.3468。筛查阈值仅为 NIR < 0.1 且 NDVI < 0；混合像元和其他水体可能漏检，暗陆地也可能被误标。3个像元在此窗口占有效陆地约0.00055%，不足以据此要求全局缓冲，也不足以断言所有海岸均无影响。

图和完整记录：`data/qa/land_mask_coast/coast_buffer_comparison.png`、`assessment.json`。先检查原始边界与海岸贴合情况；若其他海岸窗口确有持续海水混入，再比较6米等内缩方案及陆地损失。不要仅以“筛查像元为0”认定海水全部清除。

复现该窗口：

```bash
python scripts/check_land_mask_coast.py --window 9730 5105 1024 1024
```

可修改 `--window COL ROW WIDTH HEIGHT` 检查其他位置，并用不同 `--output-dir` 保存。此诊断只读取小窗口，不更新正式输入。修改简化/缓冲后应重新评估；本次表格仅针对未简化边界。

## 4. 由你分段运行

从仓库根目录逐段执行以下命令。每段失败先查看日志，解决后再继续。

```bash
conda activate fuel_mapping_env
mkdir -p data/runs/nine_scenes_land_20261014/logs
set -o pipefail
```

`pipefail` 让保存日志用的 tee 不会掩盖 Python 失败。确认磁盘空间可容纳新中间成果及临时发布文件；不要与同目录的另一运行并行。

### A. 仅检查路径和输入

```bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml --dry-run
```

检查 Selected scenes (9)、新 output_root、正确DEM、最后特征命令中的 `--land-mask`、`--land-mask-layer sardinia_region`、`--min-observations 2`。本次已有 `logs/dry_run_prepared.log` 供参考。

### B. 输入目录与验证

```bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step catalogue --to-step validation \
  2>&1 | tee data/runs/nine_scenes_land_20261014/logs/01_inputs.log
```

验收：`catalogues/catalogue_scenes.csv` 有9条场景记录；`validation_report.csv` 每景 valid=yes。数量、产品类型或报错不符时停止。

### C. 质量掩膜与地形校正

```bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step radiometric_masking --to-step topographic_correction \
  2>&1 | tee data/runs/nine_scenes_land_20261014/logs/02_preprocessing.log
```

验收：对应目录表各有9景，日志成功，无意外跳过/失败。陆地掩膜在此阶段尚不应用，这是设计如此。

### D. 同日镶嵌与时间合成

```bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step mosaicking --to-step temporal_composition \
  2>&1 | tee data/runs/nine_scenes_land_20261014/logs/03_composite.log
```

验收：8个日镶嵌、1份合成；6月28日的两景合为一个日期。合成与计数各8波段，网格对齐，计数范围应为0—8。输出在 `intermediate/planet/04_temporal_composite/`。此时先在QGIS查看合成和计数，再运行最后一步。

### E. 陆地掩膜与特征

```bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step feature_extraction --to-step feature_extraction \
  2>&1 | tee data/runs/nine_scenes_land_20261014/logs/04_features.log
```

验收：

- `processed/planet/features/derived_features.tif`：6波段；陆地外NoData，海岸纹理边缘无效区域合理。
- `feature_stack.vrt`：14波段，共同有效范围与六个派生特征共同有效范围一致。
- `feature_complete.json` 存在；不能手工补写完成标记。
- `catalogues/feature_quantization_parameters.json` 中 `land_mask` 包含文件SHA-256、图层、缓冲、简化、栅格网格、面积和统计范围；`nir_valid_pixel_count` > 0，查看P02/P98，但不要求它恰好等于本次小窗口数值。
- 原始观测计数没有被海岸掩膜改写。

如果只改了缓冲或简化参数，前面四段无须重跑。先保存要比较的特征及参数，或选择新的特征输出路径，再重跑特征步骤。原目录重算需显式加 `--overwrite`；输入掩膜内容/图层/策略改变会拒绝旧结果复用。

改变整个 output_root 后若只运行特征步骤，还必须显式在 `paths.temporal_composite_catalogue` 指向已有合成目录表，否则会到新目录找不存在的合成。

## 5. 小规模检查命令

```bash
python -m unittest discover -s tests -p 'test_*.py'
python pipelines/run_workflow.py --config configs/smoke_land_mask.yml
```

smoke 使用既有小裁剪输入（4景、3日期），独立输出在 `tests/output/smoke_land_mask`，它只是软件验证，不等于正式九景已运行。合成海岸测试包含：低海水变化不影响陆地分位数/特征、固定上下限仍执行掩膜、完整窗口剔除、瓦片halo一致、全陆地兼容、重投影/内缩/简化、无有效陆地报错、内容哈希使复用失效、失败恢复与VRT相对路径。

## 6. 正式结果和报告

九景陆地掩膜运行已完成验收。英文报告以九景成果为主案例，Nuoro–Oliena 参数敏感性实验用于说明纹理参数的选择。正式结果的统计、来源及截图说明见报告目录下的 nine_scene_results 证据包。
