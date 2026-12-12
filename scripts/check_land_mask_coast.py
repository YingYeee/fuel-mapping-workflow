"""Small raw-scene coastal QA. A dark-pixel proxy is not a validated water classification."""
from pathlib import Path
import argparse
import json
import sys
from time import perf_counter
from types import SimpleNamespace
import geopandas as gpd
import numpy as np
import rasterio
from rasterio.windows import Window
from shapely.geometry import box
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from fuel_mapping.utils.land_mask import LandMask, mask_options
from pipelines.preprocess.run_radiometric_masking import make_clear_mask


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene-id',default='20260628_101103_02_2571')
    parser.add_argument('--land-mask',type=Path,default=ROOT/'data/raw/vector/boundaries/sardinia_admin_istat_2026.gpkg')
    parser.add_argument('--land-mask-layer',default='sardinia_region')
    parser.add_argument('--window',type=int,nargs=4,metavar=('COL','ROW','WIDTH','HEIGHT'))
    parser.add_argument('--output-dir',type=Path,default=ROOT/'data/qa/land_mask_coast')
    args=parser.parse_args()
    matches=list((ROOT/'data/raw/planet/orders').rglob(args.scene_id+'_3B_AnalyticMS_SR_8b.tif'))
    if len(matches)!=1: raise ValueError(f'Expected one scene, found {len(matches)}')
    path=matches[0];udm=path.with_name(args.scene_id+'_3B_udm2.tif')
    args.output_dir.mkdir(parents=True,exist_ok=True)
    report=dict(scene_id=args.scene_id,source=str(path),
                scope='Single raw SR coastal crop with UDM2 clear mask; no topographic correction or temporal counts',
                caveat='NIR < 0.1 and NDVI < 0 is only a dark/water-like screening proxy, not ground truth.',results=[])
    with rasterio.open(path) as src, rasterio.open(udm) as quality:
        if src.crs!=quality.crs or src.transform!=quality.transform or src.shape!=quality.shape:
            raise ValueError('SR and UDM2 are not aligned')
        options=mask_options(SimpleNamespace(land_mask=args.land_mask,land_mask_layer=args.land_mask_layer))
        mask=LandMask(src,options)
        if args.window:
            window=Window(*args.window)
            if min(window.width,window.height)<=0 or min(window.col_off,window.row_off)<0 or window.col_off+window.width>src.width or window.row_off+window.height>src.height:
                raise ValueError('Window must be inside the scene with positive dimensions')
        else:
            extent=box(*src.bounds).buffer(-1800)
            boundary=gpd.GeoSeries(mask.parts).boundary.intersection(extent)
            segments=[g for g in boundary if not g.is_empty]
            if not segments: raise ValueError('No coast inside scene; specify --window')
            line=max(segments,key=lambda g:g.length)
            point=line.interpolate(line.length*.5)
            row,col=src.index(point.x,point.y)
            window=Window(col-512,row-512,1024,1024)
        raw=src.read(window=window);clear=make_clear_mask(quality.read(window=window)) & np.all(raw>0,axis=0)
        nir=raw[7]*0.0001;red=raw[5]*0.0001
        ndvi=np.divide(nir-red,nir+red,out=np.zeros_like(nir),where=(nir+red)>0)
        dark=(nir<0.1)&(ndvi<0)&clear
        rgb=np.moveaxis(raw[[5,3,1]]*.0001,0,-1)
        rgb=np.clip(rgb/.25,0,1)**.65;rgb[~clear]=0
        fig,axes=plt.subplots(2,2,figsize=(10,9),constrained_layout=True)
        base=None
        for ax,buffer in zip(axes.ravel(),(0,6,15,30)):
            opt=dict(options,inward_buffer_m=float(buffer));start=perf_counter()
            candidate=LandMask(src,opt);land=candidate.read(window);seconds=perf_counter()-start
            if base is None: base=land
            retained=land & clear;values=nir[retained]
            result=dict(inward_buffer_m=buffer,land_pixels=int(land.sum()),clear_land_pixels=int(retained.sum()),
                        excluded_from_base_pixels=int((base & ~land).sum()),
                        dark_water_like_inside_pixels=int((retained & dark).sum()),
                        dark_water_like_inside_fraction=float((retained & dark).sum()/retained.sum()) if retained.any() else None,
                        nir_p02_p98=np.percentile(values,[2,98]).tolist() if values.size else None,
                        mask_setup_and_window_seconds=seconds)
            report['results'].append(result)
            ax.imshow(rgb);ax.contour(land.astype(float),levels=[.5],colors=['#ff43db'],linewidths=.8)
            ax.contourf(np.where(dark & land,1,np.nan),levels=[.5,1.5],colors=['#00ffff'],alpha=.7)
            ax.set_title(f'Inward buffer {buffer} m | dark pixels inside: {result["dark_water_like_inside_pixels"]}')
            ax.set_axis_off()
        report['window']=[int(window.col_off),int(window.row_off),int(window.width),int(window.height)]
        report['unmasked_clear_nir_p02_p98']=np.percentile(nir[clear],[2,98]).tolist() if clear.any() else None
        report['mask_source']=mask.record
        fig.suptitle(args.scene_id+' | Magenta: land boundary; cyan: dark/water-like screening pixels\nRaw SR, local crop only; screening pixels may include land shadow',fontsize=10)
        fig.savefig(args.output_dir/'coast_buffer_comparison.png',dpi=150);plt.close(fig)
        (args.output_dir/'assessment.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report,indent=2))


if __name__=='__main__': main()
