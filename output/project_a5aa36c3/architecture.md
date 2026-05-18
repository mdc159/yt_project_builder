# Architecture & Diagrams

## Clock and Phase Synchronization Architecture

```mermaid
graph TD
    subgraph System Architecture
        A[40MHz Clock Source] -->|Daisy-Chain| B1(ESP32_1)
        B1 --> B2(ESP32_2)
        B2 --> B3(ESP32_...)
        B3 --> B8(ESP32_8)

        C[Reference ESP32] -->|Reference WiFi Packet| D{"Microstrip Distribution Network"}
        D --> B1
        D --> B2
        D --> B3
        D --> B8
    end

    subgraph Processing
        B1 -- CSI --> E["Main Processor"]
        B2 -- CSI --> E
        B3 -- CSI --> E
        B8 -- CSI --> E
        E -- Phase Correction & Processing --> F["Output Image/Location"]
    end
```

## Signal Processing Flow

```mermaid
graph LR
    A["Incoming WiFi Packet"] --> B{"8-Antenna Array"}
    B -- Raw I/Q Samples --> C{"CSI Extraction per Antenna"}
    C -- Frequency Domain CSI --> D{"Inverse Fourier Transform"}
    D -- Time Domain CIR --> E{"Phase Correction"}
    E -- Coherent CIR --> F{"Array Processing (e.g., MUSIC)"}
    F --> G["Angle of Arrival & Path Delay Estimation"]
    G --> H["Generate 2D RF Image"]
```

## PLL Phase Uncertainty Concept

```mermaid
graph TD
    A("40MHz Reference Clock") --> B{"Phase-Locked Loop (PLL)"}
    B --> C("Local Oscillator Signal")
    subgraph "Problem: Phase Uncertainty"
        C -- "Has random phase offset Φ_n for each ESP32_n" --> D["Phase Varies on Power-up"]
    end
```

