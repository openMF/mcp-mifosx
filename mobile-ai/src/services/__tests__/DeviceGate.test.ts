import {describe, it, expect, beforeEach, afterEach, jest} from '@jest/globals';
import {Platform} from 'react-native';
import {
  gateModel,
  profileDevice,
  selectBestModelForDevice,
  type DeviceProfile,
} from '../DeviceGate';
import {getDefaultModel, getModelById, type ModelConfig} from '../../config/ModelRegistry';
import DeviceInfo from 'react-native-device-info';
import {getBackendDevicesInfo} from '@pocketpalai/llama.rn';

describe('DeviceGate', () => {
  const originalPlatformOs = Platform.OS;

  beforeEach(() => {
    jest.clearAllMocks();
    (getBackendDevicesInfo as any).mockResolvedValue([]);
    Object.defineProperty(Platform, 'OS', {value: originalPlatformOs, configurable: true});
  });

  afterEach(() => {
    Object.defineProperty(Platform, 'OS', {value: originalPlatformOs, configurable: true});
  });

  const mockModel: ModelConfig = {
    ...getDefaultModel(),
    ggufArchitecture: 'qwen2',
    minRamGb: 6,
    fileSizeBytes: 5 * 1024 * 1024 * 1024, // 5 GB
    recommendedGpuLayers: 20,
  };

  const createProfile = (overrides: Partial<DeviceProfile> = {}): DeviceProfile => ({
    totalRamGb: 8,
    availableRamGb: 4,
    freeDiskGb: 32,
    brand: 'Google',
    model: 'Pixel 8',
    osVersion: '14',
    isEmulator: false,
    hasGpuAcceleration: true,
    ...overrides,
  });

  describe('gateModel', () => {
    it('blocks Clef-Flash entries whose GGUF architecture is unsupported by the runtime', () => {
      const highRamDevice = createProfile({totalRamGb: 16, freeDiskGb: 64});
      const clefQ4km = getModelById('clef-flash-q4km')!;
      const clefQ4ks = getModelById('clef-flash-q4km-small')!;

      const res1 = gateModel(clefQ4km, highRamDevice);
      const res2 = gateModel(clefQ4ks, highRamDevice);

      expect(res1.allowed).toBe(false);
      expect(res1.reason).toContain("architecture 'clef'");
      expect(res2.allowed).toBe(false);
      expect(res2.reason).toContain("architecture 'clef'");
    });

    it('blocks devices that do not meet the minimum RAM floor', () => {
      const underSpecDevice = createProfile({totalRamGb: 4});
      const result = gateModel(mockModel, underSpecDevice);

      expect(result.allowed).toBe(false);
      expect(result.recommendedGpuLayers).toBe(0);
      expect(result.reason).toContain('requires at least 6 GB');
      expect(result.reason).toContain('OOM crash');
    });

    it('blocks devices where runtime headroom falls below OS_HEADROOM_GB (1.5 GB)', () => {
      // 6.2 GB RAM - 5 GB model = 1.2 GB headroom (< 1.5 GB OS headroom)
      const tightRamDevice = createProfile({totalRamGb: 6.2});
      const result = gateModel(mockModel, tightRamDevice);

      expect(result.allowed).toBe(false);
      expect(result.recommendedGpuLayers).toBe(0);
      expect(result.reason).toContain('Minimum headroom is 1.5 GB');
    });

    it('blocks devices with insufficient disk space for the model file', () => {
      const lowDiskDevice = createProfile({freeDiskGb: 3}); // Model needs 5 GB
      const result = gateModel(mockModel, lowDiskDevice);

      expect(result.allowed).toBe(false);
      expect(result.recommendedGpuLayers).toBe(0);
      expect(result.reason).toContain('Insufficient disk space');
    });

    it('allows low free disk when model is already downloaded', () => {
      const lowDiskDevice = createProfile({freeDiskGb: 1}); // Model needs 5 GB, only 1 GB free
      const result = gateModel(mockModel, lowDiskDevice, true);

      expect(result.allowed).toBe(true);
      expect(result.recommendedGpuLayers).toBe(mockModel.recommendedGpuLayers);
      expect(result.reason).toBeUndefined();
    });

    it('allows emulators with warning and disables GPU layers', () => {
      const emulatorDevice = createProfile({isEmulator: true});
      const result = gateModel(mockModel, emulatorDevice);

      expect(result.allowed).toBe(true);
      expect(result.recommendedGpuLayers).toBe(0);
      expect(result.reason).toContain('Running on an emulator');
      expect(result.reason).toContain('GPU acceleration is disabled');
    });

    it('allows qualified real devices with GPU acceleration enabled', () => {
      const qualifiedDevice = createProfile({
        totalRamGb: 12,
        freeDiskGb: 64,
        hasGpuAcceleration: true,
      });
      const result = gateModel(mockModel, qualifiedDevice);

      expect(result.allowed).toBe(true);
      expect(result.recommendedGpuLayers).toBe(mockModel.recommendedGpuLayers);
      expect(result.reason).toBeUndefined();
    });

    it('falls back to 0 GPU layers for qualified devices without GPU acceleration', () => {
      const noGpuDevice = createProfile({
        totalRamGb: 12,
        freeDiskGb: 64,
        hasGpuAcceleration: false,
      });
      const result = gateModel(mockModel, noGpuDevice);

      expect(result.allowed).toBe(true);
      expect(result.recommendedGpuLayers).toBe(0);
    });

    it('enforces the 4 GB hard floor even for lightweight fallback models', () => {
      const smallModel = {
        ...getModelById('qwen25-1.5b-q4km')!,
        minRamGb: 3, // Simulate lax model metadata
      };
      const lowRamDevice = createProfile({totalRamGb: 3.5});
      const result = gateModel(smallModel, lowRamDevice);

      expect(result.allowed).toBe(false);
      expect(result.reason).toContain('requires at least 4 GB');
    });

    it('steps down context length and uses q8_0 KV cache when headroom is tight', () => {
      // 7.0 GB RAM with 5.0 GB model:
      // - 8192 f16 (~0.51 GB KV) => 5.51 GB => 1.49 GB left (< 1.5 GB headroom)
      // - 4096 q8_0 (~0.13 GB KV) => 5.13 GB => 1.87 GB left (>= 1.5 GB headroom)
      const tightModel: ModelConfig = {
        ...mockModel,
        maxContextLength: 8192,
        recommendedContextLength: 4096,
        kvCacheMbPer1kTokens: 64,
      };
      const device = createProfile({totalRamGb: 7.0});
      const result = gateModel(tightModel, device);

      expect(result.allowed).toBe(true);
      expect(result.recommendedContextLength).toBe(4096);
      expect(result.recommendedKvCacheType).toBe('q8_0');
    });
  });

  describe('selectBestModelForDevice', () => {
    it('skips unsupported Clef entries and selects the runtime-compatible model', () => {
      const highRam = createProfile({totalRamGb: 8, freeDiskGb: 32});
      const bestHigh = selectBestModelForDevice(highRam);
      expect(bestHigh?.model.id).toBe('qwen25-1.5b-q4km');

      const midRam = createProfile({totalRamGb: 4.5, freeDiskGb: 32, hasGpuAcceleration: false});
      const bestMid = selectBestModelForDevice(midRam);
      expect(bestMid?.model.id).toBe('qwen25-1.5b-q4km');

      const lowRam = createProfile({totalRamGb: 3, freeDiskGb: 32});
      expect(selectBestModelForDevice(lowRam)).toBeNull();
    });
  });

  describe('profileDevice', () => {
    it('queries DeviceInfo and converts memory/disk to gigabytes correctly', async () => {
      (DeviceInfo.getTotalMemory as any).mockResolvedValueOnce(8 * 1024 * 1024 * 1024);
      (DeviceInfo.getFreeDiskStorage as any).mockResolvedValueOnce(32 * 1024 * 1024 * 1024);
      (DeviceInfo.getBrand as any).mockResolvedValueOnce('Samsung');
      (DeviceInfo.getModel as any).mockResolvedValueOnce('Galaxy S24');
      (DeviceInfo.getSystemVersion as any).mockResolvedValueOnce('14');
      (DeviceInfo.isEmulator as any).mockResolvedValueOnce(false);

      const profile = await profileDevice();

      expect(profile.totalRamGb).toBeCloseTo(8, 1);
      expect(profile.freeDiskGb).toBeCloseTo(32, 1);
      expect(profile.availableRamGb).toBeCloseTo(4, 1); // 50% heuristic
      expect(profile.brand).toBe('Samsung');
      expect(profile.model).toBe('Galaxy S24');
      expect(profile.isEmulator).toBe(false);
      expect(profile.hasGpuAcceleration).toBe(true);
    });

    it('uses llama.rn getBackendDevicesInfo to disable GPU on CPU-only devices like Pixel 8', async () => {
      Object.defineProperty(Platform, 'OS', {value: 'android', configurable: true});
      (DeviceInfo.getTotalMemory as any).mockResolvedValueOnce(8 * 1024 * 1024 * 1024);
      (DeviceInfo.getFreeDiskStorage as any).mockResolvedValueOnce(32 * 1024 * 1024 * 1024);
      (DeviceInfo.getBrand as any).mockResolvedValueOnce('Google');
      (DeviceInfo.getModel as any).mockResolvedValueOnce('Pixel 8');
      (DeviceInfo.getSystemVersion as any).mockResolvedValueOnce('14');
      (DeviceInfo.isEmulator as any).mockResolvedValueOnce(false);
      (getBackendDevicesInfo as any).mockResolvedValueOnce([
        {backend: 'CPU', type: 'CPU', deviceName: 'ARMv8', maxMemorySize: 0},
      ]);

      const profile = await profileDevice();

      expect(profile.hasGpuAcceleration).toBe(false);
      expect(profile.gpuBackend).toBe('CPU');
    });

    it('detects OpenCL GPU device when reported by llama.rn getBackendDevicesInfo', async () => {
      Object.defineProperty(Platform, 'OS', {value: 'android', configurable: true});
      (DeviceInfo.getTotalMemory as any).mockResolvedValueOnce(8 * 1024 * 1024 * 1024);
      (DeviceInfo.getFreeDiskStorage as any).mockResolvedValueOnce(32 * 1024 * 1024 * 1024);
      (DeviceInfo.getBrand as any).mockResolvedValueOnce('Samsung');
      (DeviceInfo.getModel as any).mockResolvedValueOnce('SM-S911B');
      (DeviceInfo.getSystemVersion as any).mockResolvedValueOnce('14');
      (DeviceInfo.isEmulator as any).mockResolvedValueOnce(false);
      (getBackendDevicesInfo as any).mockResolvedValueOnce([
        {backend: 'CPU', type: 'CPU', deviceName: 'ARMv8', maxMemorySize: 0},
        {backend: 'OpenCL', type: 'GPU', deviceName: 'Qualcomm Adreno 740', maxMemorySize: 4e9},
      ]);

      const profile = await profileDevice();

      expect(profile.hasGpuAcceleration).toBe(true);
      expect(profile.gpuBackend).toBe('OpenCL');
      expect(profile.gpuDeviceName).toBe('Qualcomm Adreno 740');
    });
  });
});
