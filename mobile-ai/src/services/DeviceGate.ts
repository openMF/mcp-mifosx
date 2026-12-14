/**
 * DeviceGate — Runtime device capability checks and safety guardrails.
 *
 * Prevents OOM crashes by profiling device RAM and blocking
 * model loading on under-spec hardware. Mirrors PocketPal's
 * device-rule gating pattern.
 */

import DeviceInfo from 'react-native-device-info';
import {Platform} from 'react-native';
import {getBackendDevicesInfo} from '@pocketpalai/llama.rn';
import {
  MODEL_REGISTRY,
  isModelRuntimeCompatible,
  type ModelConfig,
} from '../config/ModelRegistry';

export interface DeviceProfile {
  /** Total device RAM in GB */
  totalRamGb: number;
  /** Available (free) RAM in GB at check time */
  availableRamGb: number;
  /** App process memory currently in use in GB (when reported by DeviceInfo) */
  appUsedRamGb?: number;
  /** Free disk storage in GB */
  freeDiskGb: number;
  /** Device brand (e.g., "Google", "Samsung") */
  brand: string;
  /** Device model (e.g., "Pixel 8", "SM-S911B") */
  model: string;
  /** OS version string */
  osVersion: string;
  /** Whether the device is an emulator */
  isEmulator: boolean;
  /** Whether GPU acceleration (OpenCL/Metal) is available */
  hasGpuAcceleration: boolean;
  /** Detected native GPU backend name (e.g., 'OpenCL', 'Metal', 'CPU') */
  gpuBackend?: string;
  /** Detected GPU device name when reported by llama.rn */
  gpuDeviceName?: string;
}

/**
 * Minimum device RAM (in GB) required to run any quantized LLM safely.
 */
const MIN_DEVICE_RAM_GB = 4;

/**
 * Minimum free RAM headroom (in GB) to leave for the OS and other apps.
 */
const OS_HEADROOM_GB = 1.5;

const BYTES_PER_GB = 1024 * 1024 * 1024;

/**
 * Detect whether a hardware GPU backend (Metal on iOS, OpenCL/Adreno on Android)
 * is actually available via llama.rn, falling back to a conservative heuristic
 * if native backend probing is unavailable.
 */
export async function detectGpuBackend(
  totalRamGb: number,
  isEmulator: boolean,
): Promise<{hasGpuAcceleration: boolean; gpuBackend: string; gpuDeviceName?: string}> {
  if (isEmulator) {
    return {hasGpuAcceleration: false, gpuBackend: 'CPU'};
  }

  if (Platform.OS === 'ios') {
    return {hasGpuAcceleration: true, gpuBackend: 'Metal'};
  }

  if (typeof getBackendDevicesInfo === 'function') {
    try {
      const devices = await getBackendDevicesInfo();
      if (Array.isArray(devices) && devices.length > 0) {
        const gpuDevice = devices.find(
          d =>
            d.type?.toUpperCase() === 'GPU' ||
            d.backend?.toLowerCase().includes('opencl') ||
            d.deviceName?.toLowerCase().includes('adreno'),
        );
        if (gpuDevice) {
          return {
            hasGpuAcceleration: true,
            gpuBackend: gpuDevice.backend || 'OpenCL',
            gpuDeviceName: gpuDevice.deviceName,
          };
        }
        return {hasGpuAcceleration: false, gpuBackend: 'CPU'};
      }
    } catch {
      // Fall back to heuristic if native bridge isn't ready
    }
  }

  const hasGpu = totalRamGb >= 6;
  return {
    hasGpuAcceleration: hasGpu,
    gpuBackend: hasGpu ? 'OpenCL' : 'CPU',
  };
}

/**
 * Profile the current device.
 */
export async function profileDevice(): Promise<DeviceProfile> {
  const usedMemoryPromise =
    typeof DeviceInfo.getUsedMemory === 'function'
      ? DeviceInfo.getUsedMemory().catch(() => 0)
      : Promise.resolve(0);

  const [totalRam, freeDiskStorage, brand, model, osVersion, isEmulator, usedMemory] =
    await Promise.all([
      DeviceInfo.getTotalMemory(),
      DeviceInfo.getFreeDiskStorage(),
      DeviceInfo.getBrand(),
      DeviceInfo.getModel(),
      DeviceInfo.getSystemVersion(),
      DeviceInfo.isEmulator(),
      usedMemoryPromise,
    ]);

  const totalRamGb = totalRam / BYTES_PER_GB;
  const freeDiskGb = freeDiskStorage / BYTES_PER_GB;
  const appUsedRamGb = usedMemory > 0 ? usedMemory / BYTES_PER_GB : undefined;

  // Estimate available RAM — on Android we can't get system-wide free RAM
  // from react-native-device-info, so we use a conservative heuristic:
  // assume ~50% of total RAM is available on a fresh app launch.
  const availableRamGb = totalRamGb * 0.5;

  const gpuInfo = await detectGpuBackend(totalRamGb, isEmulator);

  return {
    totalRamGb,
    availableRamGb,
    ...(appUsedRamGb !== undefined ? {appUsedRamGb} : {}),
    freeDiskGb,
    brand,
    model,
    osVersion,
    isEmulator,
    hasGpuAcceleration: gpuInfo.hasGpuAcceleration,
    gpuBackend: gpuInfo.gpuBackend,
    ...(gpuInfo.gpuDeviceName ? {gpuDeviceName: gpuInfo.gpuDeviceName} : {}),
  };
}

/**
 * Gate result indicating whether a model can be loaded on this device.
 */
export interface GateResult {
  /** Whether the model is allowed to load */
  allowed: boolean;
  /** Human-readable reason if blocked */
  reason?: string;
  /** Recommended GPU layers for this device (may be 0 for CPU-only) */
  recommendedGpuLayers: number;
  /** Recommended context length that fits safely within RAM headroom */
  recommendedContextLength: number;
  /** Recommended KV-cache quantization ('f16' or 'q8_0' when headroom is tight) */
  recommendedKvCacheType: 'f16' | 'q8_0';
}

/**
 * Estimate resident KV-cache footprint in GB for a given context length and precision.
 */
export function estimateKvCacheGb(
  model: ModelConfig,
  contextLength: number,
  kvCacheType: 'f16' | 'q8_0',
): number {
  const mbPer1k = model.kvCacheMbPer1kTokens ?? 64;
  const precisionScale = kvCacheType === 'q8_0' ? 0.5 : 1;
  return ((contextLength / 1000) * mbPer1k * precisionScale) / 1024;
}

/**
 * Check whether a model can safely run on the profiled device.
 *
 * Rules:
 * 1. Total RAM must meet both the global LLM floor (4 GB) and model's minimum.
 * 2. Estimated runtime footprint (mmap-backed model weights + resident KV cache)
 *    must leave OS_HEADROOM_GB free. If maxContextLength is too tight, steps down
 *    to recommendedContextLength with q8_0 KV cache before blocking.
 * 3. Free disk storage must be sufficient for the model file.
 * 4. Emulators get a warning but are allowed (for dev/testing).
 */
export function gateModel(
  model: ModelConfig,
  device: DeviceProfile,
  modelAlreadyDownloaded: boolean = false,
): GateResult {
  const safeFallbackCtx = model.recommendedContextLength || model.maxContextLength;

  // Rule 0: Runtime architecture compatibility (integrity checks do not imply loadability)
  if (!isModelRuntimeCompatible(model)) {
    return {
      allowed: false,
      reason:
        `${model.name} uses GGUF architecture '${model.ggufArchitecture}', ` +
        `which is not supported by the current llama.rn runtime.`,
      recommendedGpuLayers: 0,
      recommendedContextLength: safeFallbackCtx,
      recommendedKvCacheType: 'q8_0',
    };
  }

  // Rule 1: Hard RAM floor (never allow <4 GB devices or below model minimum)
  const effectiveMinRamGb = Math.max(MIN_DEVICE_RAM_GB, model.minRamGb);
  if (device.totalRamGb < effectiveMinRamGb) {
    return {
      allowed: false,
      reason:
        `This device has ${device.totalRamGb.toFixed(1)} GB RAM, ` +
        `but ${model.name} requires at least ${effectiveMinRamGb} GB. ` +
        `Loading this model would likely cause an OOM crash.`,
      recommendedGpuLayers: 0,
      recommendedContextLength: safeFallbackCtx,
      recommendedKvCacheType: 'q8_0',
    };
  }

  // Rule 2: Runtime memory estimate (weights + KV cache)
  const modelFileSizeGb = model.fileSizeBytes / BYTES_PER_GB;
  const candidates: Array<{ctx: number; kv: 'f16' | 'q8_0'}> = [
    {ctx: model.maxContextLength, kv: 'f16'},
    {ctx: safeFallbackCtx, kv: 'q8_0'},
  ];

  let selectedProfile: {ctx: number; kv: 'f16' | 'q8_0'} | null = null;
  for (const candidate of candidates) {
    const kvGb = estimateKvCacheGb(model, candidate.ctx, candidate.kv);
    const remaining = device.totalRamGb - (modelFileSizeGb + kvGb);
    if (remaining >= OS_HEADROOM_GB) {
      selectedProfile = candidate;
      break;
    }
  }

  if (!selectedProfile) {
    const minKvGb = estimateKvCacheGb(model, safeFallbackCtx, 'q8_0');
    const estimatedRuntimeGb = modelFileSizeGb + minKvGb;
    const remainingAfterLoad = device.totalRamGb - estimatedRuntimeGb;
    return {
      allowed: false,
      reason:
        `${model.name} would use ~${estimatedRuntimeGb.toFixed(1)} GB at runtime ` +
        `(including KV cache), leaving only ${remainingAfterLoad.toFixed(1)} GB for the OS. ` +
        `Minimum headroom is ${OS_HEADROOM_GB} GB.`,
      recommendedGpuLayers: 0,
      recommendedContextLength: safeFallbackCtx,
      recommendedKvCacheType: 'q8_0',
    };
  }

  // Rule 3: Disk space check (only required if model is not already downloaded)
  if (!modelAlreadyDownloaded) {
    if (device.freeDiskGb < modelFileSizeGb) {
      return {
        allowed: false,
        reason:
          `Insufficient disk space: ${device.freeDiskGb.toFixed(1)} GB free, ` +
          `but ${model.name} requires ${modelFileSizeGb.toFixed(1)} GB.`,
        recommendedGpuLayers: 0,
        recommendedContextLength: selectedProfile.ctx,
        recommendedKvCacheType: selectedProfile.kv,
      };
    }
  }

  // Emulator warning (still allowed) — checked before GPU layer calc
  // since emulators don't support GPU acceleration
  if (device.isEmulator) {
    return {
      allowed: true,
      reason:
        'Running on an emulator. Performance will be significantly degraded. ' +
        'GPU acceleration is disabled.',
      recommendedGpuLayers: 0,
      recommendedContextLength: selectedProfile.ctx,
      recommendedKvCacheType: selectedProfile.kv,
    };
  }

  // Determine GPU layers (only for real devices with verified GPU backend)
  const gpuLayers = device.hasGpuAcceleration
    ? model.recommendedGpuLayers
    : 0;

  return {
    allowed: true,
    recommendedGpuLayers: gpuLayers,
    recommendedContextLength: selectedProfile.ctx,
    recommendedKvCacheType: selectedProfile.kv,
  };
}

/**
 * Select the most capable model from the registry that passes gating for the device.
 */
export function selectBestModelForDevice(
  device: DeviceProfile,
  models: ModelConfig[] = MODEL_REGISTRY,
  downloadedModelIds: Set<string> = new Set(),
): {model: ModelConfig; gate: GateResult} | null {
  for (const model of models) {
    const gate = gateModel(model, device, downloadedModelIds.has(model.id));
    if (gate.allowed) {
      return {model, gate};
    }
  }
  return null;
}
