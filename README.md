\# GeoM-KIN: Geo-Temporal Multi-Modal Kiln Intelligence Network



\### A Geo-Temporal AI Framework for Reliable Brick-Kiln Monitoring and Environmental Risk Assessment



GeoM-KIN is an AI-driven geospatial framework designed to support large-scale brick-kiln monitoring, technology classification, environmental risk assessment, and inspection prioritisation using satellite imagery and complementary environmental datasets.



The framework combines visual, temporal, and spatial information to analyse individual brick kilns and their surrounding environments. It integrates uncertainty-aware AI predictions with geospatial indicators such as kiln density, emissions inventories, population distribution, and ambient air-quality observations to identify potential environmental hotspots.



\## Key Objectives



\- Detect and localise individual brick kilns using satellite imagery.

\- Classify kilns into different firing technologies: CFCBK, FCBK, and Zigzag.

\- Explore visual, temporal, and spatial feature integration for improved classification.

\- Identify uncertain or unreliable model predictions through an uncertainty and abstention layer.

\- Integrate emissions-related estimates and population distribution for environmental risk assessment.

\- Identify potential environmental hotspots using geospatial analysis.

\- Generate individual kiln inspection-priority rankings.

\- Provide an interactive GIS dashboard with a simulated live-monitoring environment.



\## System Architecture



The proposed GeoM-KIN framework consists of the following components:



1\. \*\*Satellite-Based Kiln Detection:\*\* YOLO-based oriented bounding box detection for locating individual kilns.

2\. \*\*Visual Feature Extraction:\*\* CNN-based representation learning from detected kiln regions.

3\. \*\*Temporal Feature Extraction:\*\* Transformer-based analysis of multi-temporal satellite observations.

4\. \*\*Spatial Feature Extraction:\*\* Graph Attention Network (GAT) for modelling geographical relationships between nearby kilns.

5\. \*\*Multi-Modal Feature Fusion:\*\* Cross-attention-based integration of visual, temporal, and spatial representations.

6\. \*\*Technology Classification:\*\* Classification of kilns into CFCBK, FCBK, and Zigzag categories.

7\. \*\*Uncertainty and Abstention:\*\* Identification of uncertain predictions and cases requiring additional verification.

8\. \*\*Environmental Risk Assessment:\*\* Integration of emissions-related indicators, population distribution, kiln concentration, and environmental context.

9\. \*\*Inspection Prioritisation:\*\* Ranking individual kilns based on potential environmental concern and verification requirements.

10\. \*\*GIS Dashboard:\*\* Interactive visualisation of kilns, clusters, environmental indicators, monitoring information, and inspection priorities.



\## Data Sources



| Dataset / Source | Purpose |

|---|---|

| SentinelKilnDB | Satellite imagery and annotated brick-kiln detections |

| Sentinel-2 | Additional multi-temporal satellite observations |

| APAD IGP Brick Kiln Inventory | Kiln information and emissions-related estimates |

| CPCB Air Quality Data | Ambient air-quality observations from monitoring stations |

| WorldPop | Population distribution and surrounding population indicators |



\### Important Data Distinctions



The framework combines data from different sources, and their meanings must remain distinct:



\- \*\*Observed:\*\* Ambient air-quality measurements from CPCB monitoring stations.

\- \*\*Inventory:\*\* Emissions-related estimates from the APAD inventory.

\- \*\*Model:\*\* AI-generated kiln detections and technology classifications.

\- \*\*Scenario / Simulated:\*\* Synthetic live-monitoring values and scenario-based changes.



CPCB ambient concentrations are not direct measurements of individual kiln emissions. Similarly, population distribution is used as an exposure-related indicator, not as a measurement of actual human exposure.



\## Technology Stack



\- \*\*Programming:\*\* Python

\- \*\*Deep Learning:\*\* PyTorch, Ultralytics YOLO

\- \*\*Computer Vision:\*\* OpenCV

\- \*\*Geospatial Processing:\*\* Rasterio, GeoPandas, Shapely, PyProj

\- \*\*Machine Learning:\*\* Scikit-learn

\- \*\*Data Processing:\*\* NumPy, Pandas

\- \*\*Backend:\*\* Python-based API

\- \*\*Frontend:\*\* Web-based interactive GIS dashboard

\- \*\*Visualisation:\*\* Interactive maps and charts



\## Repository Structure



```text

geomkin/

│

├── colab/                 # Notebook-based experimentation

│

├── config/                # Configuration files

│

├── data/

│   ├── raw/               # Original datasets (not tracked)

│   ├── interim/           # Intermediate data (not tracked)

│   ├── processed/         # Processed datasets (not tracked)

│   └── reports/           # Generated reports

│

├── frontend/              # Dashboard frontend

│

├── frontend\_data/         # Generated frontend exports

│

├── scripts/               # Data processing and pipeline scripts

│

├── src/                   # Core project modules

│

├── tests/                 # Tests

│

├── requirements.txt       # Python dependencies

├── run\_app.bat            # Starts the application

├── run\_pipeline.bat       # Runs the processing pipeline

├── README.md              # Project documentation

└── .env.example           # Environment variable template

```



\## Installation and Setup



\### 1. Clone the Repository



```bash

git clone https://github.com/Amuktha3/Brickkiln-Monitoring-System.git

cd Brickkiln-Monitoring-System

```



\### 2. Create a Virtual Environment



```bash

python -m venv .venv

```



Activate it on Windows:



```bash

.venv\\Scripts\\activate

```



\### 3. Install Dependencies



```bash

pip install -r requirements.txt

```



\### 4. Configure Environment Variables



Create a `.env` file using `.env.example` as a template.



Add the required API credentials for external data sources, where applicable.



\*\*Do not commit API keys, passwords, or other secrets to GitHub.\*\*



\### 5. Prepare the Datasets



Download and place the required datasets in the appropriate directories under `data/`.



The original datasets and generated files are excluded from Git tracking because of their size.



\### 6. Run the Application



On Windows:



```bash

run\_app.bat

```



The application can then be accessed through the local address displayed in the terminal, typically:



```text

http://localhost:8000

```



To execute the processing pipeline:



```bash

run\_pipeline.bat

```



\## Dashboard Capabilities



The interactive dashboard is designed to support:



\- Individual brick-kiln visualisation on an interactive map.

\- Kiln technology classification.

\- Geospatial clustering and density analysis.

\- Population distribution around kiln locations.

\- Emissions-related inventory visualisation.

\- Nearby CPCB monitoring-station context.

\- Potential environmental hotspot identification.

\- Individual kiln inspection-priority rankings.

\- Simulated live emissions monitoring.

\- Monitoring urgency indicators and alert visualisation.

\- Scenario-based monitoring experiments.



\## Simulated Live Monitoring



GeoM-KIN includes a simulated monitoring environment that generates illustrative kiln-level emissions variations over time.



The simulation can represent:

\- Daily operational patterns.

\- Seasonal activity variations.

\- Maintenance periods.

\- Combustion-related episodes.

\- Changes in monitoring urgency.



These values are synthetic and are intended for demonstrating the monitoring interface and testing the decision-support workflow. They are not real-time measurements from physical brick kilns.



\## Research Considerations and Limitations



\- Satellite-based classifications are model predictions and require validation.

\- Temporal analysis requires multiple suitable observations of the same kiln.

\- Spatial relationships do not independently establish causal pollution effects.

\- Inventory-based emissions estimates are not equivalent to direct stack measurements.

\- Ambient air-quality observations cannot be attributed to individual kilns without additional source-apportionment or dispersion analysis.

\- Population distribution is an indicator for potential exposure assessment, not a direct exposure measurement.

\- Inspection-priority rankings are decision-support outputs, not legal determinations of non-compliance.



\## Project Status



GeoM-KIN is an ongoing research and prototype-development project. Its components are being developed and integrated for satellite-based kiln intelligence, uncertainty-aware classification, geospatial environmental assessment, and inspection prioritisation.



\## Intended Impact



The framework aims to support more informed environmental monitoring by moving beyond kiln detection and classification towards integrated geospatial assessment and individual inspection prioritisation.



By combining AI predictions, environmental inventories, population indicators, and interactive GIS visualisation, GeoM-KIN seeks to provide a structured decision-support approach for identifying locations that may require further environmental investigation.



\---



\*\*Project:\*\* GeoM-KIN  

\*\*Focus:\*\* AI | Remote Sensing | Geospatial Intelligence | Environmental Monitoring | Risk Assessment  

\*\*Repository:\*\* https://github.com/Amuktha3/Brickkiln-Monitoring-System



