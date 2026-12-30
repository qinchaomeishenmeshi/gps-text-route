# RouteText Studio · GPS 跑图文字路线规划器

输入任意城市/定位与目标文案（如 `2026`、`2026-2027`、`LOVE`、`RUN`），基于 **OpenStreetMap 免费真实路网 + OSMnx/Shapely 拓扑清洗 + 单字弹性吸附 + Viterbi 联合路口规划**，自动在目标位置附近生成可实际跑步/骑行的文字轨迹，支持实时手动拖拽微调、动态试跑预览与标准 **GPX 1.1** 导出。

![RouteText Studio Preview](docs/preview.png)

## 核心特性

- **零费用、免绑卡**：默认采用 Esri 高清卫星图 / OSM 街道图 / Carto 暗色图 + OpenStreetMap Overpass 真实路网 + Nominatim 地点搜索（带本地 `.cache/` 缓存）。
- **可选 Google Maps 底图**：右上角设置弹窗可填入自己的 Google Maps JavaScript API Key 一键切换，并内置中国大陆 `WGS-84 → GCJ-02` 自动纠偏开关。
- **工业级路网拓扑清洗（OSMnx + Shapely）**：自动折叠冗余节点、保留弯曲道路真实 `LineString` 几何、合并双幅双向隔离主干道交叉口并裁剪死胡同。
- **单字独立弹性吸附 + 多排布模式**：自动识别当地路网主方向，支持 **单行弹性贴路 / 双行弹性叠排 / 折角弹性贴路 / 弧线环路跟随**，并逐字对齐真实街区边界与十字路口。
- **防封口 DP + Viterbi 联合寻路**：多入口动态规划最小化回头路并保护字符开口区（防止连接线或绕路把 `2`/`6`/`7`/`0` 封口变形）；真实四维评分（形状贴合、绕路控制、低重复率、开口清晰度）杜绝虚高打分。
- **专业手动拖拽编辑 & 试跑动画**：
  - **拖单字**：单独拖动任意字符或调其宽高/倾角，实时重贴真实道路；
  - **拖拐点**：拖动任意路口白点改走隔壁街道、点击橙线插入新拐点、右键删除多余拐点；
  - 支持 **30 步撤销（`Cmd/Ctrl + Z`）**、**全屏地图编辑**、**动态模拟试跑动画**与 **一键导出 GPX 1.1**（可导入佳明 / 高驰 / Keep / Strava / 行者）。

## 快速启动

### 1. 安装依赖（Python 3.10+）

```bash
pip install -r requirements.txt
```

### 2. 启动本地服务

```bash
python3 -m uvicorn backend.app:app --host 127.0.0.1 --port 8765
```

在浏览器访问：`http://127.0.0.1:8765`

### 3. 运行自动化测试

```bash
python3 -m pytest -q tests/test_matcher.py
```

## 项目结构

```text
gps-text-route/
├── backend/
│   ├── app.py        # FastAPI 服务（规划 / 微调 / 单字重贴 / 拐点重连 / GPX 导出）
│   ├── glyphs.py     # 单线低折返 DP 字库、开口禁忌区、CharBox 弹性模型
│   ├── osm.py        # Nominatim 地理编码、Overpass 容错抓取与缓存、OSMnx/Shapely 路网清洗
│   └── matcher.py    # 主倾角识别、单字弹性对齐、Viterbi 路口吸附、四维评分与 GPX 导出
├── frontend/
│   ├── index.html    # 交互式 Web 界面（原生 <dialog> 设置弹窗、双分页侧栏、吸底操作栏）
│   ├── styles.css    # 深色毛玻璃主题与响应式布局
│   └── app.js        # Leaflet/Google Maps 双底图引擎、拖单字/拖拐点编辑与动态试跑动画
├── tests/
│   └── test_matcher.py
├── requirements.txt
└── LICENSE
```

## License

MIT
