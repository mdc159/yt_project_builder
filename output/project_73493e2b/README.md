# Project Overview

**Type:** Electronics

**Summary:** This project demonstrates the creation of a 'WiFi camera' using an array of ESP32 microcontrollers. The system, named ESPARGOS, can visualize the location, movement, and propagation paths of WiFi signals in real-time by processing Channel State Information (CSI). It can track devices through walls and even be used for advanced indoor localization techniques.

## Bill of Materials
- 1x ESPARGOS ESP32-based WiFi Sensing Array (A custom PCB with 8x ESP32-S2F microcontrollers and 8 antennas. The project website https://espargos.net has hardware design files and more information.)
- 1x ESP32 Microcontroller (An additional ESP32 is used to provide phase reference packets for synchronization.)
- 1x Laptop/Computer (Used for running the processing software and displaying the visualizations.)
- 1x Power over Ethernet (PoE) Switch or Injector (The array is powered via PoE to simplify wiring.)
- 1x Webcam (Used to capture a video feed for overlaying the WiFi signal visualization.)
- 1x WiFi Signal Source (An unmodified smartphone or any other WiFi-enabled device.)
- 1x Ethernet Cable (To connect the array to the PoE switch/computer.)

## Instructions
1. The video is a demonstration of a completed project rather than a step-by-step build guide. The core of the project is the ESPARGOS hardware and software, available at https://espargos.net.
2. Conceptual Steps:
3. 1. Obtain or build the ESPARGOS antenna array. This is a custom PCB that houses 8 ESP32s, antennas, and circuitry for clock and phase synchronization.
4. 2. Set up the hardware. Mount the array on a tripod and connect it to a PoE switch/injector for power and data. Connect a webcam to the computer.
5. 3. Flash the custom firmware onto all ESP32s on the array. The firmware is designed to capture Channel State Information (CSI) from incoming WiFi packets.
6. 4. Use the provided Python library on a host computer to communicate with the array.
7. 5. The system achieves phase coherence across all ESP32s. This is done by distributing a common 40MHz clock signal and using a dedicated ESP32 to send reference packets for phase synchronization.
8. 6. Run a demo application, such as the camera overlay. The software receives CSI data (amplitude and phase for each subcarrier) from all 8 antennas.
9. 7. The software processes this data. It can perform a Fourier Transform to get the channel impulse response (time-domain view) and apply array processing algorithms (like MUSIC) to estimate the Angle of Arrival (AoA) of the WiFi signals.
10. 8. The processed data is then visualized. For the camera overlay, the signal strength and location are drawn as a colored 'blob' on top of the live webcam feed.
11. 9. Explore advanced features like tracking through non-metallic walls, observing reflections from metallic surfaces, and using directional antennas.
12. 10. For indoor localization, multiple arrays can be used for triangulation (based on AoA) or trilateration (based on Time Difference of Arrival - TDoA). The video also demonstrates 'Channel Charting', a neural network approach to learn the environment's geometry and locate transmitters even in non-line-of-sight scenarios.
