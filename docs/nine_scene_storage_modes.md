# 九景处理的两种节省磁盘方式

适用配置：九景已通过输入验证的 `configs/nine_scenes_land.yml`。它指向筛选过的 SR 订单目录，并沿用九景陆地掩膜的处理参数。

## 现有命令的行为

运行入口是 pipelines/run_workflow.py。只传 --config 会从建档跑到特征提取；--from-step 和 --to-step 指定包含两端的阶段范围。后续阶段从对应目录表读取已生成的栅格。当前入口会保留每个阶段的栅格和目录表；没有自动清理参数。--overwrite 是重算与替换开关。

目前正式九景已完成质量掩膜和地形校正。磁盘实测如下，文件夹显示值已取整：

| 目录 | 当前占用 |
|---|---:|
| intermediate/planet/01_radiometric_masked/ | 约 6.5 GiB |
| intermediate/planet/02_topographic_corrected/ | 约 16 GiB |
| intermediate/dem/ | 约 281 MiB |
| 整个九景运行目录 | 约 23 GiB |

后续阶段的峰值还包括当时正在写的栅格和暂存文件，不能用末尾保留下来的体积估算。

## 按实际依赖判断清理时机

| 候选产物 | 何时可以清理 | 清理前应保留的证据或文件 |
|---|---|---|
| 质量掩膜 GeoTIFF | 地形校正的 9 张输出验收通过，且地形诊断资料已保存 | 正式报告需要同景同窗的校正前后样例。先保存样窗栅格、位置、统计与配对图，或保留选定一景的掩膜和校正 TIFF 直到完成诊断。 |
| 地形校正 GeoTIFF | 8 张日镶嵌 GeoTIFF 验收通过，且该阶段的报告证据已保存 | 日镶嵌由临时 VRT 写成独立 GeoTIFF。只有临时 VRT 继续引用校正影像。 |
| 日镶嵌 GeoTIFF | 时间合成和有效观测计数都已写出，配套完成记录存在，并验收通过 | 保留日镶嵌目录表和处理统计，便于查日期、尺寸、输入景和耗时。清理后，重算时间合成要先恢复日镶嵌。 |
| 30 m 地表模型、坡度和坡向 | 地形校正与报告用的地形诊断均结束 | 仅约 281 MiB，可优先保留，方便复查。 |
| 合成反射率、观测计数、派生特征 TIFF 和特征 VRT | 作为本次正式成果保留 | VRT 直接引用合成反射率与派生特征 TIFF。观测计数用于报告、验收与重新提取特征。保留配套完成记录和相对目录结构。 |

原始影像、UDM2、输入地表模型、陆地边界、配置、目录表和日志都保留。清理只针对上述中间栅格。清理后，早期目录表仍是处理记录，其部分路径会指向已清理的文件。

## 方法一：一次启动，按验收结果自动清理

适合将来重复跑完整流程。自动清理目前是改进方案，现有命令还不会执行。建议在统一入口外做一层调用，沿用现有各阶段命令，显式开启清理后才执行删除：

1. 建档 → 输入验证 → 质量掩膜 → 地形校正。核对校正输出数量与场景表一致，栅格可读，网格和波段正确。若正式报告还需要校正前后资料，先导出或者按场景保留需要的配对文件。然后清理掩膜栅格。
2. 跑同日镶嵌。用场景表中的实际日期数核对产物，九景案例应有 8 天，6 月 28 日应有两景。核对日镶嵌 GeoTIFF 实际能读取像元，再清理校正栅格。
3. 跑时间合成。核对合成与计数两个栅格对齐、可读取，保存配套完成记录，再清理日镶嵌栅格。
4. 跑特征提取并读取 14 波段 VRT。保留合成反射率与计数、最终特征和全部运行记录。

自动清理的保护：只清理由该作业生成并登记的文件，路径必须在该作业专属输出根目录下的指定阶段目录内。阶段失败、结果缺失、报告证据尚未就绪，或者输出路径无法确认时，停止清理。默认先保留中间文件，可通过预览列出待删路径和空间。实际删除后记录文件名及时间。允许从已验收的下游阶段续跑，重算某阶段之前应检查其输入仍在。

按整批阶段清理的方案仍须容纳校正时同时存在的掩膜和校正影像，本次两类一度约 22 GiB。如果未来机器连这个峰值都容不下，进一步的方案才是按景生成掩膜和校正、逐景验收后删除；这会牵涉目录表更新和中断续跑设计。

## 方法二：用现有入口分段跑，验收后手动清理

适合当前九景。先保存报告需要的校正前后样例，再清理不需要的掩膜栅格。地形校正影像继续作为镶嵌输入。

从 fuel-mapping-workflow 目录运行：

~~~bash
conda activate fuel_mapping_env
set -o pipefail
run=data/outputs/nine_scenes
~~~

以下三条分开执行，每次先核对结果再进入下一段：

~~~bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step mosaicking --to-step mosaicking \
  2>&1 | tee "$run/logs/03a_mosaicking.log"
~~~

验收 8 张可读的日镶嵌 TIFF 后，按上表清理不再需要的地形校正 TIFF。

~~~bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step temporal_composition --to-step temporal_composition \
  2>&1 | tee "$run/logs/03b_temporal_composition.log"
~~~

验收合成反射率、观测计数和完成记录后，清理日镶嵌 TIFF。若还要对照早期日期或重新选日期，先保留相应 TIFF。

~~~bash
python pipelines/run_workflow.py --config configs/nine_scenes_land.yml \
  --from-step feature_extraction --to-step feature_extraction \
  2>&1 | tee "$run/logs/04_features.log"
~~~

验收特征 TIFF、14 波段 VRT（实际读取像元）、量化参数和陆地掩膜。不要清空整个 intermediate 目录，合成反射率和观测计数也在这里。

如果等最终九景验收后再清理，现有约 107 GiB 的可用空间提供了保留中间数据的余量。较早清理降低占用，代价是之后遇到复查或重算时需要从尚存的上游输入重建。
