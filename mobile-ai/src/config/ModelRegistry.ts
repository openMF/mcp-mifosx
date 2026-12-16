/**
 * ModelRegistry — Static registry of known GGUF models with device requirements.
 *
 * Provides model metadata, download URLs, and hardware gating rules
 * for on-device inference using llama.rn.
 */

export interface ModelConfig {
  /** Unique identifier */
  id: string;
  /** Display name */
  name: string;
  /** HuggingFace repo slug */
  hfRepo: string;
  /** GGUF filename on HuggingFace */
  ggufFilename: string;
  /** Direct download URL (constructed from HF repo) */
  downloadUrl: string;
  /** File size in bytes (approximate, for progress tracking and disk checks) */
  fileSizeBytes: number;
  /** Optional expected SHA-256 hex digest for post-download integrity validation */
  sha256?: string;
  /** Quantization method */
  quantization: string;
  /** Parameter count string */
  parameterCount: string;
  /** Architecture family label */
  architecture: string;
  /** GGUF `general.architecture` identifier validated against the runtime */
  ggufArchitecture: string;
  /** Maximum context window supported */
  maxContextLength: number;
  /** Safe mobile default context window when memory headroom is tight */
  recommendedContextLength: number;
  /** Estimated f16 KV-cache footprint in MB per 1,000 context tokens */
  kvCacheMbPer1kTokens: number;
  /** Minimum device RAM in GB to load this model */
  minRamGb: number;
  /** Recommended number of GPU layers (0 = CPU only) */
  recommendedGpuLayers: number;
  /** Whether this model supports tool/function calling */
  supportsToolCalling: boolean;
  /** Whether to use the GGUF embedded Jinja chat template during completion */
  useJinjaTemplate?: boolean;
  /** Brief description */
  description: string;
}

/**
 * Known model configurations.
 *
 * The primary target is the Cloudflare Clef-Flash 4-bit GGUF.
 * We also include a smaller Q4_K_S variant and a lightweight 1.5B fallback
 * model for devices with 4-6 GB RAM.
 */
export const MODEL_REGISTRY: ModelConfig[] = [
  {
    id: 'clef-flash-q4km',
    name: 'Clef-Flash Q4_K_M',
    hfRepo: 'bartowski/Cloudflare_clef-flash-GGUF',
    ggufFilename: 'Cloudflare_clef-flash-Q4_K_M.gguf',
    downloadUrl:
      'https://huggingface.co/bartowski/Cloudflare_clef-flash-GGUF/resolve/main/Cloudflare_clef-flash-Q4_K_M.gguf',
    fileSizeBytes: 6_040_541_344, // ~5.63 GiB
    sha256: 'cf747351878a0e569fd9d6681395bd723e111f63a4f6fe6e26e7563dfdfa9b0a',
    quantization: 'Q4_K_M',
    parameterCount: '9B',
    architecture: 'Qwen3.5',
    ggufArchitecture: 'clef',
    maxContextLength: 8192,
    recommendedContextLength: 4096,
    kvCacheMbPer1kTokens: 64,
    minRamGb: 6,
    recommendedGpuLayers: 20,
    supportsToolCalling: true,
    useJinjaTemplate: true,
    description:
      'Cloudflare Clef-Flash — 9B decision model (Qwen3.5 backbone). ' +
      '4-bit quantized for mobile inference. Designed for structured decision schemas.',
  },
  {
    id: 'clef-flash-q4km-small',
    name: 'Clef-Flash Q4_K_S',
    hfRepo: 'bartowski/Cloudflare_clef-flash-GGUF',
    ggufFilename: 'Cloudflare_clef-flash-Q4_K_S.gguf',
    downloadUrl:
      'https://huggingface.co/bartowski/Cloudflare_clef-flash-GGUF/resolve/main/Cloudflare_clef-flash-Q4_K_S.gguf',
    fileSizeBytes: 5_727_934_624, // ~5.33 GiB
    sha256: 'ec1472cd7c72cf933ca2da528c466e0932d7814aca503de53965417eec5b49c2',
    quantization: 'Q4_K_S',
    parameterCount: '9B',
    architecture: 'Qwen3.5',
    ggufArchitecture: 'clef',
    maxContextLength: 4096,
    recommendedContextLength: 2048,
    kvCacheMbPer1kTokens: 64,
    minRamGb: 5,
    recommendedGpuLayers: 16,
    supportsToolCalling: true,
    useJinjaTemplate: true,
    description:
      'Smaller Q4_K_S variant of Clef-Flash for devices with tighter RAM budgets.',
  },
  {
    id: 'qwen25-1.5b-q4km',
    name: 'Qwen2.5 1.5B Instruct Q4_K_M',
    hfRepo: 'Qwen/Qwen2.5-1.5B-Instruct-GGUF',
    ggufFilename: 'qwen2.5-1.5b-instruct-q4_k_m.gguf',
    downloadUrl:
      'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf',
    fileSizeBytes: 1_117_320_736, // ~1.04 GiB
    sha256: '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e',
    quantization: 'Q4_K_M',
    parameterCount: '1.5B',
    architecture: 'Qwen2.5',
    ggufArchitecture: 'qwen2',
    maxContextLength: 8192,
    recommendedContextLength: 4096,
    kvCacheMbPer1kTokens: 28,
    minRamGb: 4,
    recommendedGpuLayers: 28,
    supportsToolCalling: true,
    useJinjaTemplate: true,
    description:
      'Lightweight 1.5B Qwen2.5 fallback model for mid-tier devices (4-6 GB RAM) ' +
      'that cannot safely run the 9B Clef-Flash model.',
  },
];

/**
 * GGUF `general.architecture` values verified in the bundled
 * `@pocketpalai/llama.rn` (`0.8.1-0`) `llama-arch.cpp`.
 * Notably, `'clef'` is not yet supported by this runtime.
 */
export const SUPPORTED_GGUF_ARCHITECTURES: ReadonlySet<string> = new Set([
  'qwen',
  'qwen2',
  'qwen2moe',
  'qwen2vl',
  'qwen3',
  'qwen3moe',
  'qwen3vl',
  'qwen3vlmoe',
]);

/**
 * Check whether the bundled llama.rn runtime can load this model's GGUF architecture.
 * File size and SHA-256 checksums verify artifact integrity, not runtime compatibility.
 */
export function isModelRuntimeCompatible(model: ModelConfig): boolean {
  return SUPPORTED_GGUF_ARCHITECTURES.has(model.ggufArchitecture.toLowerCase());
}

/**
 * Validate that a ModelConfig entry has well-formed metadata and HuggingFace URL.
 */
export function validateModelConfig(model: ModelConfig): string[] {
  const errors: string[] = [];
  if (!model.id.trim()) errors.push('Model id is required.');
  if (!model.name.trim()) errors.push('Model name is required.');
  if (!model.ggufArchitecture.trim()) errors.push(`Model '${model.id}' ggufArchitecture is required.`);
  if (!model.ggufFilename.endsWith('.gguf')) {
    errors.push(`Model '${model.id}' filename must end with .gguf.`);
  }
  const expectedUrl = `https://huggingface.co/${model.hfRepo}/resolve/main/${model.ggufFilename}`;
  if (model.downloadUrl !== expectedUrl) {
    errors.push(`Model '${model.id}' downloadUrl does not match hfRepo/ggufFilename.`);
  }
  if (model.fileSizeBytes <= 0) errors.push(`Model '${model.id}' fileSizeBytes must be positive.`);
  if (model.minRamGb <= 0) errors.push(`Model '${model.id}' minRamGb must be positive.`);
  if (model.maxContextLength <= 0 || model.recommendedContextLength <= 0) {
    errors.push(`Model '${model.id}' context lengths must be positive.`);
  }
  if (model.recommendedContextLength > model.maxContextLength) {
    errors.push(`Model '${model.id}' recommendedContextLength exceeds maxContextLength.`);
  }
  if (model.sha256 !== undefined && !/^[a-fA-F0-9]{64}$/.test(model.sha256)) {
    errors.push(`Model '${model.id}' sha256 must be a 64-character hex string.`);
  }
  return errors;
}

/**
 * Return runtime-compatible models ordered from most capable to lightest that meet a RAM floor.
 */
export function getModelsForRam(totalRamGb: number): ModelConfig[] {
  return MODEL_REGISTRY.filter(
    m => isModelRuntimeCompatible(m) && totalRamGb >= m.minRamGb,
  );
}

/**
 * Look up a model by its ID.
 */
export function getModelById(id: string): ModelConfig | undefined {
  return MODEL_REGISTRY.find(m => m.id === id);
}

/**
 * Get the default model configuration.
 */
export function getDefaultModel(): ModelConfig {
  return MODEL_REGISTRY[0];
}
