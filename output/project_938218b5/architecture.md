# Architecture & Diagrams

## ESPARGOS System Architecture

```mermaid
graph TD
    subgraph "WiFi Environment"
        A[WiFi Source e.g., Smartphone] -- WiFi Signal --> B{ESPARGOS Array}
    end
    subgraph "ESPARGOS Array"
        B -- CSI Data --> C[Laptop for Processing]
        D[Webcam] -- Video Feed --> C
    end
    subgraph "Processing & Visualization"
        C -- "1. Process CSI (AoA, ToA)" --> E{Overlay Generation}
        C -- "2. Combine with Video" --> E
        E -- Final Image --> F[Display]
    end
```

## Clock Distribution and Phase Synchronization

```mermaid
graph TD
    subgraph "Synchronization System"
        A[40MHz Clock Source] --> B(Clock Distribution Network)
        C[Reference ESP32] --> D(Wired Phase Reference Packet)
        D --> E{RF Splitter Network}
    end
    subgraph "Receiver Array"
        B --> R1[ESP32 Receiver 1]
        B --> R2[ESP32 Receiver 2]
        B --> R3[...]
        B --> R8[ESP32 Receiver 8]
        E --> R1
        E --> R2
        E --> R3
        E --> R8
    end
    R1 -- CSI --> F[Main Processor]
    R2 -- CSI --> F
    R3 -- CSI --> F
    R8 -- CSI --> F
    F -- "Calculates Phase Offsets" --> F
```

## ESP32 Receiver Chain

```mermaid
graph LR
    A[...from Antenna] --> LNA
    subgraph "Phase Locked Loop (RFPLL)"
        direction LR
        Ref[40MHz Reference] --> PD(Phase Detector)
        VCO_out --> Div(÷N)
        Div --> PD
        PD --> LF(Loop Filter)
        LF --> VCO
        VCO --> VCO_out[Local Oscillator 2.412~2.472 GHz]
    end
    VCO_out --> IQ(I/Q Mixer)
    LNA --> IQ
    IQ --> LPF(Low Pass Filter)
    LPF --> ADC(Analog-to-Digital Converter)
    ADC --> DB[Digital Baseband]
```

