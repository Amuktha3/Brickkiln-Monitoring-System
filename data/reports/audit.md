# GeoM-KIN dataset audit


## 1. SentinelKilnDB

```
split  tiles  tiles_with_kilns  boxes
 test  18492             10278  12819
train  71856             47214  63787
  val  23952             15738  21042
```

Totals: 114,300 tiles (published 114,300), 97,648 boxes (published 97,648), 41,070 negative tiles.

Boxes per class and split:

```
split  CFCBK  FCBK  Zigzag
 test    349  7023    5447
train   2032 34292   27463
  val    649 11339    9054
```

Tiles sharing identical lat/lon names: 0

**Unique kilns after merging boxes within 40 m: 60,265** (published unique kilns 62,671). Kilns seen in >1 tile: 28,040; with conflicting class labels: 0; spanning >1 split: 14,553 (**train/test leakage risk - use a spatially blocked split**).

Unique kilns per class:

```
 class  unique_kilns  published
  FCBK         32615      33963
Zigzag         25776      26764
 CFCBK          1874       1944
```

Bounding box of kilns: lat 20.863..37.477, lon 61.250..95.919

## 2. APAD

```
                                                                                         file  rows                                                                                                                                       columns
github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\Archive\IND\Brick_Kilns_IGP_emissions_IND.csv 34466 id, lat, lon, type, state, schools1km, hosp1km, pop1km, avg_bricks, emf_coal(pm2.5), pm2.5d(kg), emf_coal(pm10), pm10d(kg), emf_coal(nox) ...
     github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\Archive\IND\Brick_Kilns_IGP_IND-Main.csv 34466                                                                                        id, lat, lon, type, state, schools1km, hosp1km, pop1km
         github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\Archive\IND\Brick_Kilns_IND-Main.csv 34466                                            id, name, lat, lon, type, fuel, state, country, status, capacity, emfpm10, pm10, emfpm25, pm25 ...
    github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\Archive\IND\Brick_Kilns_IND-Main_coal.csv 34466                                           id, name, lat, lon, type, fuel, region, country, status, capacity, emfpm10, pm10, emfpm25, pm25 ...
        github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\corrected\Brick_Kilns_IND_biomass.csv 22459                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
           github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\corrected\Brick_Kilns_IND_coal.csv 22459                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
             github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\misc\Brick_Kilns_IGP_IND-edu.csv 34466                                                         id, lat, lon, type, state, BUFF_DIST, ORIG_FID, Shape_Length, Shape_Area, Point_Count
          github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\misc\Brick_Kilns_IGP_IND-health.csv 34466                                                         id, lat, lon, type, state, BUFF_DIST, ORIG_FID, Shape_Length, Shape_Area, Point_Count
                         github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\misc\pop_ind_1km.csv 34466                   OBJECTID_1, COUNT, AREA, MIN, MAX, RANGE, MEAN, STD, SUM, VARIETY, MAJORITY, MAJORITY_COUNT, MAJORITY_PERCENT, MINORITY ...
         github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\with_FPs\Brick_Kilns_IND_biomass.csv 34466                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
            github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\with_FPs\Brick_Kilns_IND_coal.csv 34466                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
                                      github\asset_data_csvs\Brick_Kilns_IND-Main_biomass.csv 34466                                            id, name, lat, lon, type, fuel, state, country, status, capacity, emfpm10, pm10, emfpm25, pm25 ...
                                         github\asset_data_csvs\Brick_Kilns_IND-Main_coal.csv 34466                                           id, name, lat, lon, type, fuel, region, country, status, capacity, emfpm10, pm10, emfpm25, pm25 ...
                                           s3\asset_igp_csvs\Brick_Kilns_IND-Main_biomass.csv 22459                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
                                              s3\asset_igp_csvs\Brick_Kilns_IND-Main_coal.csv 22459                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
                                                   s3\asset_igp_csvs\Brick_Kilns_IND_coal.csv 22459                         id, lat, lon, type, fuel, state, country, status, capacity_tonnes, emfpm10, pm10_t_yr, emfpm25, pm25_t_yr, emfso2 ...
```

Reference inventory used below: `github\Asset Data\IGP\Asset_Data_IGP\Brick Kiln\corrected\Brick_Kilns_IND_biomass.csv` (22,459 rows)

`type` values: FCBK (13,600), ZZ (8,859)

`status` values: operating (22,459)

`state` values: Uttar Pradesh (11,456), Bihar (4,151), West Bengal (2,470), Haryana (1,810), Punjab (1,600), Rajasthan (793), Uttarakhand (153), Jharkhand (16), NCT of Delhi (9), Chandigarh (1)

`country` values: India (22,459)

Rows with coordinates outside South Asia: 0; exact duplicate coordinates: 0

Emission columns (t/yr) summary:

```
    field   count  mean  std   min   25%   50%   75%   max
pm10_t_yr 22459.0  5.06 0.69  4.21  4.21  5.61  5.61  5.61
pm25_t_yr 22459.0  2.73 0.37  2.27  2.27  3.03  3.03  3.03
 so2_t_yr 22459.0 21.58 2.93 17.95 17.95 23.94 23.94 23.94
 Nox_t_yr 22459.0  4.87 0.66  4.05  4.05  5.40  5.40  5.40
```

## 3. Geo-referencing check and SKDB-APAD match preview

SKDB kiln extent: lat 20.863..37.477, lon 61.250..95.919 (60,265 kilns)  
APAD kiln extent: lat 21.670..32.334, lon 72.733..88.990 (22,459 kilns)

```
 anchor  median_dist_to_APAD_m  share_within_100m
 center                 2111.1              0.314
topleft                 2135.3              0.005
```

→ Tile names behave like the **center** of the tile. This matches the default used by script 01.

APAD kilns inside the SKDB footprint: 22,459

| radius | APAD kilns with an SKDB kiln within radius |
|---|---|
| 50 m | 84.1% |
| 100 m | 84.6% |
| 200 m | 87.3% |
| 500 m | 93.0% |

Type agreement for pairs within 100 m: **86.1%** of 19,003 pairs

```
APAD \ SKDB  CFCBK  FCBK  Zigzag
       FCBK    353  9205    1673
     Zigzag     23   591    7158
```

These are nearest-neighbour previews only. The real matcher (next step) must enforce one-to-one matches, keep ambiguous cases separate and record provenance.

## 4. WorldPop

`ind_pop_2024_CN_100m_R2024A_v1.tif`: CRS EPSG:4326, 35040×34507 px, res 0.000833°, bounds (68.196, 6.756, 97.396, 35.512), nodata -99999.0

Total population in raster: 1,444.4 million

## 5. CPCB / OpenAQ

data.gov.in snapshots: 3,914 rows, 567 stations, 567 with coordinates.
Pollutants: CO, NH3, NO2, OZONE, PM10, PM2.5, SO2
Time span: 20-11-2026 10:00:00 → 20-11-2026 10:00:00 (1 snapshots)
