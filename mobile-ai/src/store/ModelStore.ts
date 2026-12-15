/**
 * ModelStore — MobX store managing the full model lifecycle.
 *
 * Handles model downloading, loading into llama.rn context,
 * generation with streaming tokens, and safe cleanup with
 * the "generation lease" pattern to prevent use-after-free crashes.
 *
 * Architecture mirrors pocketpal-ai's ModelStore:
 * - Single active context at a time
 * - Lease-based generation lifecycle
 * - Abort-before-free safety
 */

import { makeAutoObservable, runInAction } from 'mobx';
import { Platform } from 'react-native';
import { initLlama, type LlamaContext } from '@pocketpalai/llama.rn';
import RNFS from 'react-native-fs';
import type { ModelConfig } from '../config/ModelRegistry';
import { MODEL_REGISTRY, getDefaultModel } from '../config/ModelRegistry';
import {
  profileDevice,
  gateModel,
  selectBestModelForDevice,
  type DeviceProfile,
  type GateResult,
} from '../services/DeviceGate';

/** Possible states of the model lifecycle */
export type ModelState =
  | 'idle'
  | 'downloading'
  | 'loading'
  | 'ready'
  | 'generating'
  | 'unloading'
  | 'error';

/** Download progress info */
export interface DownloadProgress {
  bytesWritten: number;
  contentLength: number;
  percent: number;
}

/** Generation result with benchmarking metrics */
export interface GenerationResult {
  text: string;
  tokensGenerated: number;
  /** Tokens per second */
  tokPerSec: number;
  /** Time to first token in ms */
  ttftMs: number;
  /** Total generation time in ms */
  totalMs: number;
  /** Peak memory during generation (estimated) */
  peakMemoryMb: number;
  /** Whether generation was stopped early */
  stopped: boolean;
}

/** Native runtime backend info reported by llama.rn after context initialization */
export interface RuntimeBackendInfo {
  androidLib?: string;
  gpu: boolean;
  gpuDevice?: string;
  reasonNoGPU?: string;
}

/**
 * MobX store for model lifecycle management.
 */
export class ModelStore {
  // ── Observable State ───────────────────────────────────────────────
  state: ModelState = 'idle';
  activeModel: ModelConfig | null = null;
  deviceProfile: DeviceProfile | null = null;
  gateResult: GateResult | null = null;
  runtimeBackend: RuntimeBackendInfo | null = null;
  error: string | null = null;

  downloadProgress: DownloadProgress | null = null;
  loadProgress: number = 0; // 0-100

  lastResult: GenerationResult | null = null;
  streamingTokens: string = '';

  // ── Private State ──────────────────────────────────────────────────
  private context: LlamaContext | null = null;
  private generationLease: AbortController | null = null;
  private generationPromise: Promise<GenerationResult> | null = null;
  private unloadPromise: Promise<void> | null = null;
  private loadTokenCounter: number = 0;
  private activeLoadToken: number | null = null;
  private initializationPending: boolean = false;
  private benchmarkAbortController: AbortController | null = null;
  private downloadJobId: number | null = null;
  private downloadTokenCounter: number = 0;
  private activeDownloadToken: number | null = null;

  constructor() {
    makeAutoObservable(this, {}, { autoBind: true });
  }

  // ── Computed ───────────────────────────────────────────────────────
  get isReady(): boolean {
    return this.state === 'ready';
  }

  get isGenerating(): boolean {
    return this.state === 'generating';
  }

  get modelFilePath(): string {
    if (!this.activeModel) return '';
    return `${RNFS.DocumentDirectoryPath}/models/${this.activeModel.ggufFilename}`;
  }

  // ── Device Profiling ───────────────────────────────────────────────

  /**
   * Profile the device and gate the given model.
   */
  async profileAndGate(model?: ModelConfig): Promise<GateResult> {
    const target = model ?? getDefaultModel();
    const [profile, exists] = await Promise.all([
      profileDevice(),
      this.checkModelExists(target),
    ]);

    const result = gateModel(target, profile, exists);

    runInAction(() => {
      this.deviceProfile = profile;
      this.gateResult = result;
      this.activeModel = target;
    });

    return result;
  }

  /**
   * Profile the device and automatically pick the best supported model from the registry.
   */
  async profileAndSelectBestModel(): Promise<{ model: ModelConfig; gate: GateResult } | null> {
    const [profile, existenceChecks] = await Promise.all([
      profileDevice(),
      Promise.all(
        MODEL_REGISTRY.map(async m => ({
          id: m.id,
          exists: await this.checkModelExists(m),
        })),
      ),
    ]);
    const downloadedIds = new Set(
      existenceChecks.filter(c => c.exists).map(c => c.id),
    );
    const best = selectBestModelForDevice(profile, MODEL_REGISTRY, downloadedIds);

    if (!best) {
      const fallback = getDefaultModel();
      const gate = gateModel(fallback, profile, downloadedIds.has(fallback.id));
      runInAction(() => {
        this.deviceProfile = profile;
        this.gateResult = gate;
        this.activeModel = fallback;
      });
      return null;
    }

    runInAction(() => {
      this.deviceProfile = profile;
      this.gateResult = best.gate;
      this.activeModel = best.model;
    });

    return best;
  }

  // ── Model Download & Validation ────────────────────────────────────

  /**
   * Validate an on-disk model file's existence, non-empty size, and optional SHA-256 checksum.
   */
  async validateModelFile(
    filePath: string,
    model: ModelConfig,
    options: { expectedMinBytes?: number; verifyChecksum?: boolean } = {},
  ): Promise<{ valid: boolean; reason?: string }> {
    const { expectedMinBytes, verifyChecksum = false } = options;
    const exists = await RNFS.exists(filePath);
    if (!exists) {
      return { valid: false, reason: 'Model file does not exist.' };
    }

    if (typeof RNFS.stat === 'function') {
      const fileStat = await RNFS.stat(filePath);
      const size = Number(fileStat?.size ?? 0);
      if (size <= 0) {
        return { valid: false, reason: 'Model file is empty (0 bytes).' };
      }
      if (expectedMinBytes && expectedMinBytes > 0 && size < expectedMinBytes) {
        return {
          valid: false,
          reason: `Downloaded file is incomplete (${size} of ${expectedMinBytes} bytes).`,
        };
      }
    }

    if (verifyChecksum && model.sha256 && typeof RNFS.hash === 'function') {
      const actualHash = (await RNFS.hash(filePath, 'sha256')).toLowerCase();
      if (actualHash !== model.sha256.toLowerCase()) {
        return {
          valid: false,
          reason: `SHA-256 checksum mismatch (expected ${model.sha256}, got ${actualHash}).`,
        };
      }
    }

    return { valid: true };
  }

  /**
   * Check if a valid non-empty model file already exists on disk.
   * Skips multi-GB SHA-256 hashing so UI state checks stay instant.
   */
  async checkModelExists(model?: ModelConfig): Promise<boolean> {
    const target = model ?? this.activeModel ?? getDefaultModel();
    const path = `${RNFS.DocumentDirectoryPath}/models/${target.ggufFilename}`;
    const check = await this.validateModelFile(path, target, { verifyChecksum: false });
    return check.valid;
  }

  private async safeUnlink(filePath: string): Promise<void> {
    try {
      if (await RNFS.exists(filePath)) {
        await RNFS.unlink(filePath);
      }
    } catch {
      // Ignore cleanup errors
    }
  }

  /**
   * Download the model GGUF from HuggingFace to local storage.
   *
   * Downloads to a per-operation temporary .part file first, validates size and
   * optional SHA-256 checksum, then promotes to the final path only if this
   * operation still owns the active download token.
   */
  async downloadModel(model?: ModelConfig): Promise<void> {
    const target = model ?? this.activeModel ?? getDefaultModel();
    const opToken = ++this.downloadTokenCounter;
    this.activeDownloadToken = opToken;
    const isOwner = (): boolean => this.activeDownloadToken === opToken;

    if (this.downloadJobId !== null) {
      RNFS.stopDownload(this.downloadJobId);
      this.downloadJobId = null;
    }

    // Ensure models directory exists
    const modelsDir = `${RNFS.DocumentDirectoryPath}/models`;
    const dirExists = await RNFS.exists(modelsDir);
    if (!isOwner()) return;
    if (!dirExists) {
      await RNFS.mkdir(modelsDir);
      if (!isOwner()) return;
    }

    const destPath = `${modelsDir}/${target.ggufFilename}`;
    const partPath = `${destPath}.${opToken}.part`;

    // Skip if a valid model already exists; otherwise remove corrupted file and re-download
    const existingValidation = await this.validateModelFile(destPath, target, {
      verifyChecksum: false,
    });
    if (!isOwner()) return;
    if (existingValidation.valid) {
      console.log(`[ModelStore] Model already downloaded: ${destPath}`);
      runInAction(() => {
        this.activeModel = target;
        this.state = 'idle';
        this.activeDownloadToken = null;
      });
      return;
    }
    if (await RNFS.exists(destPath)) {
      if (!isOwner()) return;
      console.warn(`[ModelStore] Removing invalid existing model (${existingValidation.reason}): ${destPath}`);
      await RNFS.unlink(destPath);
      if (!isOwner()) return;
    }

    runInAction(() => {
      this.state = 'downloading';
      this.activeModel = target;
      this.error = null;
      this.downloadProgress = { bytesWritten: 0, contentLength: target.fileSizeBytes, percent: 0 };
    });

    try {
      let expectedContentLength = 0;

      const download = RNFS.downloadFile({
        fromUrl: target.downloadUrl,
        toFile: partPath,
        progressInterval: 500,
        begin: (res) => {
          if (!isOwner()) return;
          if (res.contentLength > 0) {
            expectedContentLength = res.contentLength;
          }
        },
        progress: (res) => {
          if (!isOwner()) return;
          if (res.contentLength > 0) {
            expectedContentLength = res.contentLength;
          }
          runInAction(() => {
            if (!isOwner()) return;
            const contentLength = res.contentLength > 0 ? res.contentLength : target.fileSizeBytes;
            this.downloadProgress = {
              bytesWritten: res.bytesWritten,
              contentLength,
              percent: Math.round((res.bytesWritten / contentLength) * 100),
            };
          });
        },
      });

      if (!isOwner()) {
        RNFS.stopDownload(download.jobId);
        await this.safeUnlink(partPath);
        return;
      }
      this.downloadJobId = download.jobId;
      const result = await download.promise;

      if (!isOwner()) {
        await this.safeUnlink(partPath);
        return;
      }

      if (result.statusCode !== 200) {
        await this.safeUnlink(partPath);
        throw new Error(`Download failed with status ${result.statusCode}`);
      }

      const expectedBytes =
        expectedContentLength > 0
          ? expectedContentLength
          : result.bytesWritten > 0
            ? result.bytesWritten
            : target.fileSizeBytes;
      const partValidation = await this.validateModelFile(partPath, target, {
        expectedMinBytes: expectedBytes,
        verifyChecksum: true,
      });

      if (!isOwner()) {
        await this.safeUnlink(partPath);
        return;
      }

      if (!partValidation.valid) {
        throw new Error(partValidation.reason ?? 'Downloaded model failed integrity validation.');
      }

      // Promote .part to final destination while still owning the active download
      await RNFS.moveFile(partPath, destPath);

      if (!isOwner()) return;

      runInAction(() => {
        this.state = 'idle';
        this.downloadProgress = null;
        this.downloadJobId = null;
        this.activeDownloadToken = null;
      });

      console.log(`[ModelStore] Download complete: ${destPath}`);
    } catch (err: any) {
      await this.safeUnlink(partPath);

      if (!isOwner()) {
        return;
      }

      // If cancelled via cancelDownload(), isOwner() is false so shared state is untouched.
      runInAction(() => {
        if (this.state === 'downloading') {
          this.state = 'error';
          this.error = `Download failed: ${err.message}`;
        }
        this.downloadProgress = null;
        this.downloadJobId = null;
        this.activeDownloadToken = null;
      });
    }
  }

  /**
   * Cancel an in-progress download and invalidate its operation token.
   */
  cancelDownload(): void {
    const hadActiveDownload =
      this.activeDownloadToken !== null ||
      this.downloadJobId !== null ||
      this.state === 'downloading';

    this.activeDownloadToken = null;

    if (this.downloadJobId !== null) {
      RNFS.stopDownload(this.downloadJobId);
    }

    if (hadActiveDownload) {
      runInAction(() => {
        if (this.state === 'downloading') {
          this.state = 'idle';
        }
        this.downloadProgress = null;
        this.downloadJobId = null;
      });
    }
  }

  // ── Model Loading (llama.rn Context) ───────────────────────────────

  /**
   * Load the GGUF model into a llama.rn context.
   *
   * This allocates native memory for the model weights, KV-cache,
   * and tokenizer. The context must be released before loading
   * another model.
   *
   * Rejects immediately unless state is 'idle', and sets state to
   * 'loading' synchronously before any async work to prevent
   * concurrent loadModel calls from invoking initLlama twice.
   * A cancelled initialization also blocks new loads until its context
   * has been released.
   */
  async loadModel(): Promise<void> {
    if (this.state !== 'idle') {
      throw new Error(`Cannot load model in state '${this.state}'. Model must be in 'idle' state.`);
    }

    if (this.initializationPending) {
      throw new Error('Previous model initialization is still pending.');
    }

    if (!this.activeModel) {
      throw new Error('No active model set. Call profileAndGate() first.');
    }

    if (!this.gateResult?.allowed) {
      const reason =
        this.gateResult?.reason ??
        'Device or model is not supported. Call profileAndGate() first.';
      runInAction(() => {
        this.state = 'error';
        this.error = reason;
      });
      throw new Error(reason);
    }

    // Set loading state synchronously to prevent concurrent calls
    const loadToken = ++this.loadTokenCounter;
    this.activeLoadToken = loadToken;
    const isLoadCancelled = () => this.activeLoadToken !== loadToken;

    this.state = 'loading';
    this.error = null;
    this.loadProgress = 0;

    // Safety: unload any existing context
    if (this.context) {
      await this.unloadModel();
      if (isLoadCancelled()) {
        return;
      }
      // Restore loading state and re-arm token after unload
      this.activeLoadToken = loadToken;
      runInAction(() => {
        this.state = 'loading';
        this.error = null;
        this.loadProgress = 0;
      });
    }

    const modelPath = this.modelFilePath;
    const exists = await RNFS.exists(modelPath);
    if (isLoadCancelled()) {
      return;
    }
    if (!exists) {
      runInAction(() => {
        this.state = 'error';
        this.error = `Model file not found at ${modelPath}. Download it first.`;
      });
      throw new Error(`Model file not found at ${modelPath}. Download it first.`);
    }

    this.initializationPending = true;
    try {
      const gpuLayers = this.gateResult?.recommendedGpuLayers ?? 0;
      const contextLength =
        this.gateResult?.recommendedContextLength ?? this.activeModel.maxContextLength;
      const kvCacheType = this.gateResult?.recommendedKvCacheType;
      // Disable mlock on Android so mmap weights remain demand-paged and
      // do not trigger Android Low Memory Killer on 6-8 GB devices.
      const useMlock = Platform.OS !== 'android';

      const ctx = await initLlama(
        {
          model: modelPath,
          n_ctx: contextLength,
          n_gpu_layers: gpuLayers,
          ...(kvCacheType === 'q8_0' ? {cache_type_k: 'q8_0', cache_type_v: 'q8_0'} : {}),
          use_mlock: useMlock,
          use_mmap: true,
        },
        (progress: number) => {
          if (isLoadCancelled()) return;
          runInAction(() => {
            if (this.state === 'loading') {
              this.loadProgress = Math.max(0, Math.min(100, Math.round(progress)));
            }
          });
        },
      );

      if (isLoadCancelled()) {
        try {
          await ctx.release();
        } catch {
          // Ignore release errors for cancelled initialization
        }
        return;
      }

      const backendInfo: RuntimeBackendInfo = {
        androidLib: ctx.androidLib,
        gpu: Boolean(ctx.gpu),
        gpuDevice: ctx.gpuDevice,
        reasonNoGPU: ctx.reasonNoGPU || undefined,
      };

      runInAction(() => {
        this.context = ctx;
        this.runtimeBackend = backendInfo;
        this.state = 'ready';
        this.loadProgress = 100;
      });

      console.log(
        `[ModelStore] Model loaded: ${this.activeModel.name} ` +
        `(${gpuLayers} GPU layers, ctx=${contextLength}, ` +
        `lib=${backendInfo.androidLib ?? 'default'}, gpu=${backendInfo.gpu}` +
        `${backendInfo.gpuDevice ? `, device=${backendInfo.gpuDevice}` : ''}` +
        `${backendInfo.reasonNoGPU ? `, reasonNoGPU=${backendInfo.reasonNoGPU}` : ''})`,
      );
    } catch (err: any) {
      if (isLoadCancelled()) {
        return;
      }
      runInAction(() => {
        this.state = 'error';
        this.error = `Failed to load model: ${err.message}`;
        this.loadProgress = 0;
        this.runtimeBackend = null;
      });
      throw err;
    } finally {
      runInAction(() => {
        this.initializationPending = false;
      });
      if (this.activeLoadToken === loadToken) {
        this.activeLoadToken = null;
      }
    }
  }

  /**
   * Unload the model context and free native memory.
   *
   * CRITICAL: This implements the "generation lease" pattern.
   * If a generation is in progress, we stop the completion,
   * await the in-flight promise, then release the context.
   * Concurrent unloadModel() calls share a single in-flight promise
   * so native context.release() can never double-free.
   */
  async unloadModel(): Promise<void> {
    // Cancel any in-flight loadModel() so a late initLlama() resolution releases immediately
    this.loadTokenCounter++;
    this.activeLoadToken = null;

    if (this.unloadPromise) {
      return this.unloadPromise;
    }

    if (!this.context) {
      runInAction(() => {
        this.state = 'idle';
        this.loadProgress = 0;
        this.runtimeBackend = null;
      });
      return;
    }

    const work = (async () => {
      runInAction(() => {
        this.state = 'unloading';
      });

      // Step 1: Stop any active generation and await its completion
      if (this.generationLease || this.generationPromise) {
        console.log('[ModelStore] Stopping active generation before unload...');
        this.generationLease?.abort();

        try {
          await this.context?.stopCompletion();
        } catch {
          // Ignore — completion may have already finished
        }

        if (this.generationPromise) {
          try {
            await this.generationPromise;
          } catch {
            // Expected — aborted generations may reject
          }
        }

        runInAction(() => {
          this.generationLease = null;
          this.generationPromise = null;
        });
      }

      // Step 2: Release the native context
      const ctx = this.context;
      try {
        await ctx?.release();
        console.log('[ModelStore] Context released.');
      } catch (err: any) {
        console.warn('[ModelStore] Error releasing context:', err.message);
      }

      runInAction(() => {
        this.context = null;
        this.runtimeBackend = null;
        this.state = 'idle';
        this.loadProgress = 0;
        this.streamingTokens = '';
      });
    })();

    this.unloadPromise = work.finally(() => {
      this.unloadPromise = null;
    });
    return this.unloadPromise;
  }

  // ── Text Generation ────────────────────────────────────────────────

  /**
   * Run a completion against the loaded model.
   *
   * Uses the generation lease pattern: acquires a lease (AbortController)
   * before starting, and the lease MUST be held until the completion
   * finishes or is aborted.
   *
   * @param prompt - The input prompt
   * @param maxTokens - Maximum tokens to generate (default: 512)
   * @param temperature - Sampling temperature (default: 0.7)
   * @param systemPrompt - System prompt (default: banking assistant)
   * @returns GenerationResult with metrics
   */
  async generate(
    prompt: string,
    maxTokens: number = 512,
    temperature: number = 0.7,
    systemPrompt: string = 'You are a helpful banking assistant for Mifos X / Apache Fineract.',
  ): Promise<GenerationResult> {
    if (!this.context) {
      throw new Error('No model loaded. Call loadModel() first.');
    }

    if (this.state !== 'ready') {
      throw new Error(`Cannot generate in state '${this.state}'. Model must be in 'ready' state.`);
    }

    // Acquire generation lease and set state synchronously
    const lease = new AbortController();
    this.generationLease = lease;
    this.state = 'generating';
    this.streamingTokens = '';
    this.lastResult = null;
    this.error = null;

    const startTime = performance.now();
    let firstTokenTime: number | null = null;
    let tokenCount = 0;

    const generationWork = (async (): Promise<GenerationResult> => {
      try {
        const messages = [
          { role: 'system', content: systemPrompt },
          { role: 'user', content: prompt },
        ];
        const stopTokens = ['</s>', '<|endoftext|>', '<|im_end|>'];
        let completionParams: Record<string, any> = {
          messages,
          ...(this.activeModel?.useJinjaTemplate ? { jinja: true } : {}),
          n_predict: maxTokens,
          temperature,
          top_p: 0.9,
          top_k: 40,
          stop: stopTokens,
        };

        // Pre-format chat when supported so a Stop during formatting cancels before
        // native RNLlama.completion() calls rewind() and clears is_interrupted.
        const ctxAny = this.context! as any;
        if (typeof ctxAny.getFormattedChat === 'function') {
          const formatted = await ctxAny.getFormattedChat(messages, undefined, {
            jinja: this.activeModel?.useJinjaTemplate,
          });
          if (lease.signal.aborted) {
            const cancelledResult: GenerationResult = {
              text: '',
              tokensGenerated: 0,
              tokPerSec: 0,
              ttftMs: 0,
              totalMs: Math.round(performance.now() - startTime),
              peakMemoryMb: 0,
              stopped: true,
            };
            runInAction(() => {
              this.lastResult = cancelledResult;
              if (this.state === 'generating') {
                this.state = 'ready';
              }
              this.generationLease = null;
              this.generationPromise = null;
            });
            return cancelledResult;
          }

          if (formatted?.type === 'jinja') {
            completionParams = {
              prompt: formatted.prompt || '',
              ...(typeof formatted.chat_format === 'number' ? { chat_format: formatted.chat_format } : {}),
              ...(formatted.grammar ? { grammar: formatted.grammar } : {}),
              ...(typeof formatted.grammar_lazy === 'boolean' ? { grammar_lazy: formatted.grammar_lazy } : {}),
              ...(formatted.grammar_triggers ? { grammar_triggers: formatted.grammar_triggers } : {}),
              ...(formatted.preserved_tokens ? { preserved_tokens: formatted.preserved_tokens } : {}),
              n_predict: maxTokens,
              temperature,
              top_p: 0.9,
              top_k: 40,
              stop: [...stopTokens, ...(formatted.additional_stops ?? [])],
            };
          } else {
            completionParams = {
              prompt: formatted?.prompt || '',
              n_predict: maxTokens,
              temperature,
              top_p: 0.9,
              top_k: 40,
              stop: stopTokens,
            };
          }
        } else if (lease.signal.aborted) {
          const cancelledResult: GenerationResult = {
            text: '',
            tokensGenerated: 0,
            tokPerSec: 0,
            ttftMs: 0,
            totalMs: Math.round(performance.now() - startTime),
            peakMemoryMb: 0,
            stopped: true,
          };
          runInAction(() => {
            this.lastResult = cancelledResult;
            if (this.state === 'generating') {
              this.state = 'ready';
            }
            this.generationLease = null;
            this.generationPromise = null;
          });
          return cancelledResult;
        }

        const result = await this.context!.completion(
          completionParams as any,
          (data) => {
            // Streaming token callback — re-assert stopCompletion if native rewind cleared it
            if (lease.signal.aborted) {
              this.context?.stopCompletion().catch(() => {});
              return;
            }

            if (firstTokenTime === null) {
              firstTokenTime = performance.now();
            }
            tokenCount++;

            runInAction(() => {
              this.streamingTokens += data.token;
            });
          },
        );

        const endTime = performance.now();
        const totalMs = endTime - startTime;
        const ttftMs = firstTokenTime !== null ? firstTokenTime - startTime : totalMs;
        // Use decode duration (after first token) for fallback tok/s calculation
        const decodeDuration = firstTokenTime !== null ? endTime - firstTokenTime : totalMs;
        const fallbackTokPerSec = firstTokenTime !== null && decodeDuration > 0
          ? (tokenCount / (decodeDuration / 1000))
          : 0;

        const tokensGenerated = result.timings?.predicted_n ?? result.tokens_predicted ?? tokenCount;
        const tokPerSec = result.timings?.predicted_per_second ?? fallbackTokPerSec;

        const genResult: GenerationResult = {
          text: result.text ?? this.streamingTokens,
          tokensGenerated,
          tokPerSec: Math.round(tokPerSec * 100) / 100,
          ttftMs: Math.round(ttftMs),
          totalMs: Math.round(totalMs),
          peakMemoryMb: 0, // Would need native instrumentation
          stopped: lease.signal.aborted || Boolean(result.interrupted),
        };

        runInAction(() => {
          this.lastResult = genResult;
          if (this.state === 'generating') {
            this.state = 'ready';
          }
          this.generationLease = null;
          this.generationPromise = null;
        });

        return genResult;
      } catch (err: any) {
        const endTime = performance.now();

        if (lease.signal.aborted) {
          // Clean abort — not an error
          const genResult: GenerationResult = {
            text: this.streamingTokens,
            tokensGenerated: tokenCount,
            tokPerSec: 0,
            ttftMs: firstTokenTime !== null ? firstTokenTime - startTime : 0,
            totalMs: Math.round(endTime - startTime),
            peakMemoryMb: 0,
            stopped: true,
          };

          runInAction(() => {
            this.lastResult = genResult;
            // Only restore to 'ready' if we're not being unloaded
            if (this.state === 'generating') {
              this.state = 'ready';
            }
            this.generationLease = null;
            this.generationPromise = null;
          });

          return genResult;
        }

        runInAction(() => {
          this.state = 'error';
          this.error = `Generation failed: ${err.message}`;
          this.generationLease = null;
          this.generationPromise = null;
        });

        throw err;
      }
    })();

    this.generationPromise = generationWork;
    return generationWork;
  }

  /**
   * Stop an in-progress generation and wait for the decode promise to settle.
   *
   * Returning a Promise that awaits `generationPromise` ensures callers performing
   * rapid "Stop -> Send" or "Stop -> Unload" transitions cannot race `this.state`.
   */
  async stopGeneration(): Promise<void> {
    const lease = this.generationLease;
    const inFlight = this.generationPromise;

    if (!lease && !inFlight) {
      return;
    }

    if (lease && !lease.signal.aborted) {
      console.log('[ModelStore] Stopping generation...');
      lease.abort();
    }

    try {
      await this.context?.stopCompletion();
    } catch {
      // Ignore — completion may have already finished
    }

    if (inFlight) {
      try {
        await inFlight;
      } catch {
        // Expected — aborted generations may reject
      }
    }
  }

  // ── App Lifecycle & Memory Pressure ──────────────────────────────

  startBenchmark(): AbortSignal {
    this.benchmarkAbortController?.abort();
    const controller = new AbortController();
    this.benchmarkAbortController = controller;
    return controller.signal;
  }

  cancelBenchmark(): void {
    if (this.benchmarkAbortController && !this.benchmarkAbortController.signal.aborted) {
      this.benchmarkAbortController.abort();
    }
  }

  endBenchmark(): void {
    this.benchmarkAbortController = null;
  }

  /**
   * Cancel any active benchmark sequence and pause active generation when the app
   * moves to the background so native decode threads do not keep running unobserved.
   */
  async handleAppBackground(): Promise<void> {
    this.cancelBenchmark();
    if (this.isGenerating) {
      await this.stopGeneration();
    }
  }

  /**
   * Cancel pending loads and release loaded contexts on OS memory pressure.
   * A cancelled native initialization is released when it finishes.
   */
  async handleMemoryWarning(): Promise<void> {
    if (this.context || this.state === 'loading') {
      console.warn('[ModelStore] Memory warning received — unloading model.');
      await this.unloadModel();
    }
  }

  // ── Cleanup ────────────────────────────────────────────────────────

  /**
   * Full cleanup — stop generation, unload model, reset all state.
   */
  async dispose(): Promise<void> {
    this.cancelDownload();

    await this.stopGeneration();
    await this.unloadModel();

    runInAction(() => {
      this.state = 'idle';
      this.activeModel = null;
      this.deviceProfile = null;
      this.gateResult = null;
      this.runtimeBackend = null;
      this.error = null;
      this.lastResult = null;
      this.streamingTokens = '';
    });
  }

  /**
   * Delete the downloaded model file from disk.
   */
  async deleteModelFile(model?: ModelConfig): Promise<void> {
    const target = model ?? this.activeModel;
    if (!target) return;

    const path = `${RNFS.DocumentDirectoryPath}/models/${target.ggufFilename}`;
    const exists = await RNFS.exists(path);
    if (exists) {
      await RNFS.unlink(path);
      console.log(`[ModelStore] Deleted model file: ${path}`);
    }
  }
}

/**
 * Singleton instance for the app.
 */
export const modelStore = new ModelStore();
