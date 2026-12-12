import { describe, it, expect, beforeEach, afterEach, jest } from '@jest/globals';
import { Platform } from 'react-native';
import { ModelStore } from '../ModelStore';
import { getDefaultModel, getModelById } from '../../config/ModelRegistry';
import RNFS from 'react-native-fs';
import { initLlama } from '@pocketpalai/llama.rn';
import DeviceInfo from 'react-native-device-info';

describe('ModelStore', () => {
  let store: ModelStore;
  const originalPlatformOs = Platform.OS;

  const mockContext = {
    gpu: true,
    gpuDevice: 'Qualcomm Adreno 740',
    reasonNoGPU: '',
    androidLib: 'rnllama_jni_v8_2_dotprod_i8mm_opencl',
    completion: jest.fn(),
    stopCompletion: jest.fn<() => Promise<void>>().mockResolvedValue(undefined),
    release: jest.fn<() => Promise<void>>().mockResolvedValue(undefined),
  };

  beforeEach(() => {
    jest.clearAllMocks();
    Object.defineProperty(Platform, 'OS', { value: originalPlatformOs, configurable: true });
    store = new ModelStore();
    (initLlama as any).mockResolvedValue(mockContext);
    (RNFS.exists as any).mockResolvedValue(true);
    (RNFS.stat as any).mockResolvedValue({ size: getDefaultModel().fileSizeBytes });
    (RNFS.hash as any).mockResolvedValue(getDefaultModel().sha256);
    (RNFS.mkdir as any).mockResolvedValue(undefined);
    (RNFS.moveFile as any).mockResolvedValue(undefined);
    (RNFS.unlink as any).mockResolvedValue(undefined);

    (DeviceInfo.getTotalMemory as any).mockResolvedValue(12 * 1024 * 1024 * 1024);
    (DeviceInfo.getFreeDiskStorage as any).mockResolvedValue(64 * 1024 * 1024 * 1024);
    (DeviceInfo.getBrand as any).mockResolvedValue('Google');
    (DeviceInfo.getModel as any).mockResolvedValue('Pixel 8 Pro');
    (DeviceInfo.getSystemVersion as any).mockResolvedValue('14');
    (DeviceInfo.isEmulator as any).mockResolvedValue(false);
  });

  afterEach(() => {
    Object.defineProperty(Platform, 'OS', { value: originalPlatformOs, configurable: true });
  });

  describe('initial state', () => {
    it('initializes in idle state without active model or error', () => {
      expect(store.state).toBe('idle');
      expect(store.isReady).toBe(false);
      expect(store.isGenerating).toBe(false);
      expect(store.activeModel).toBeNull();
      expect(store.error).toBeNull();
      expect(store.downloadProgress).toBeNull();
      expect(store.lastResult).toBeNull();
    });
  });

  describe('profileAndGate', () => {
    it('rejects unsupported Clef default model via gateResult while recording profile', async () => {
      const result = await store.profileAndGate();

      expect(result.allowed).toBe(false);
      expect(result.reason).toContain("architecture 'clef'");
      expect(store.deviceProfile).toBeDefined();
      expect(store.deviceProfile?.totalRamGb).toBeCloseTo(12, 1);
      expect(store.activeModel?.id).toBe(getDefaultModel().id);
      expect(store.gateResult).toEqual(result);
    });

    it('profiles runtime-compatible model and sets allowed gateResult', async () => {
      const qwen = getModelById('qwen25-1.5b-q4km')!;
      const result = await store.profileAndGate(qwen);

      expect(result.allowed).toBe(true);
      expect(store.activeModel?.id).toBe('qwen25-1.5b-q4km');
      expect(store.gateResult).toEqual(result);
    });

    it('selects lightweight fallback model on mid-tier 4.5 GB devices', async () => {
      (DeviceInfo.getTotalMemory as any).mockResolvedValueOnce(4.5 * 1024 * 1024 * 1024);

      const selected = await store.profileAndSelectBestModel();

      expect(selected?.model.id).toBe('qwen25-1.5b-q4km');
      expect(selected?.gate.allowed).toBe(true);
      expect(store.activeModel?.id).toBe('qwen25-1.5b-q4km');
    });
  });

  describe('downloadModel', () => {
    it('skips download if model file already exists on disk without hashing', async () => {
      await store.profileAndGate();
      (RNFS.exists as any).mockResolvedValue(true);

      await store.downloadModel();

      expect(RNFS.downloadFile).not.toHaveBeenCalled();
      expect(RNFS.hash).not.toHaveBeenCalled();
      expect(store.state).toBe('idle');
    });

    it('downloads model to .part file and moves to destination on success', async () => {
      await store.profileAndGate();
      (RNFS.exists as any).mockImplementation((path: string) =>
        Promise.resolve(path.endsWith('.part')),
      );

      let capturedStateDuringDownload = '';
      let progressCapturedPercent = 0;

      (RNFS.downloadFile as any).mockImplementation(({ progress }: any) => {
        capturedStateDuringDownload = store.state;
        if (progress) {
          progress({ bytesWritten: 2_800_000_000, contentLength: 5_600_000_000 });
          progressCapturedPercent = store.downloadProgress?.percent ?? 0;
        }
        return {
          jobId: 42,
          promise: Promise.resolve({ statusCode: 200 }),
        };
      });

      await store.downloadModel();

      expect(capturedStateDuringDownload).toBe('downloading');
      expect(progressCapturedPercent).toBe(50);
      expect(RNFS.mkdir).toHaveBeenCalled();
      expect(RNFS.moveFile).toHaveBeenCalledWith(
        expect.stringMatching(/\.part$/),
        expect.stringMatching(/clef-flash-Q4_K_M\.gguf$/),
      );
      expect(store.state).toBe('idle');
      expect(store.downloadProgress).toBeNull();
    });

    it('cleans up .part file and sets error state when download fails', async () => {
      await store.profileAndGate();
      (RNFS.exists as any).mockResolvedValue(false);

      (RNFS.downloadFile as any).mockReturnValue({
        jobId: 10,
        promise: Promise.resolve({ statusCode: 500 }),
      });

      await store.downloadModel();

      expect(store.state).toBe('error');
      expect(store.error).toContain('Download failed with status 500');
      expect(RNFS.moveFile).not.toHaveBeenCalled();
    });

    it('fails download and cleans up .part file on SHA-256 mismatch', async () => {
      const modelWithHash = {
        ...getDefaultModel(),
        sha256: 'a'.repeat(64),
      };
      await store.profileAndGate(modelWithHash);
      (RNFS.exists as any).mockImplementation((path: string) =>
        Promise.resolve(path.endsWith('.part')),
      );
      (RNFS.hash as any).mockResolvedValueOnce('b'.repeat(64));
      (RNFS.downloadFile as any).mockReturnValue({
        jobId: 11,
        promise: Promise.resolve({ statusCode: 200, bytesWritten: 5_600_000_000 }),
      });

      await store.downloadModel(modelWithHash);

      expect(store.state).toBe('error');
      expect(store.error).toContain('SHA-256 checksum mismatch');
      expect(RNFS.moveFile).not.toHaveBeenCalled();
    });

    it('removes corrupted 0-byte existing file and re-downloads', async () => {
      await store.profileAndGate();
      (RNFS.exists as any).mockResolvedValue(true);
      (RNFS.stat as any)
        .mockResolvedValueOnce({ size: 0 }) // existing file is empty/corrupt
        .mockResolvedValue({ size: 5_600_000_000 }); // downloaded .part file is valid
      (RNFS.downloadFile as any).mockReturnValue({
        jobId: 12,
        promise: Promise.resolve({ statusCode: 200, bytesWritten: 5_600_000_000 }),
      });

      await store.downloadModel();

      expect(RNFS.unlink).toHaveBeenCalledWith(expect.stringMatching(/Cloudflare_clef-flash-Q4_K_M\.gguf$/));
      expect(RNFS.downloadFile).toHaveBeenCalled();
      expect(store.state).toBe('idle');
    });

    it('rejects truncated HTTP 200 downloads smaller than expected contentLength', async () => {
      await store.profileAndGate();
      (RNFS.exists as any).mockImplementation((path: string) =>
        Promise.resolve(path.endsWith('.part')),
      );
      (RNFS.stat as any).mockResolvedValueOnce({ size: 1_000_000 });
      (RNFS.downloadFile as any).mockImplementation(({ begin }: any) => {
        if (begin) {
          begin({ jobId: 13, statusCode: 200, contentLength: 6_040_541_344, headers: {} });
        }
        return {
          jobId: 13,
          promise: Promise.resolve({ statusCode: 200, bytesWritten: 1_000_000 }),
        };
      });

      await store.downloadModel();

      expect(store.state).toBe('error');
      expect(store.error).toContain('Downloaded file is incomplete');
      expect(RNFS.moveFile).not.toHaveBeenCalled();
    });

    it('isolates cancelled download from a replacement download using operation tokens and distinct .part paths', async () => {
      const qwen = getModelById('qwen25-1.5b-q4km')!;
      await store.profileAndGate(qwen);

      const toFiles: string[] = [];
      let rejectFirst!: (err: Error) => void;
      let resolveSecond!: (val: { statusCode: number; bytesWritten: number }) => void;

      (RNFS.exists as any).mockImplementation((path: string) =>
        Promise.resolve(path.endsWith('.part')),
      );
      (RNFS.stat as any).mockResolvedValue({ size: qwen.fileSizeBytes });
      (RNFS.hash as any).mockResolvedValue(qwen.sha256);

      (RNFS.downloadFile as any)
        .mockImplementationOnce(({ toFile }: any) => {
          toFiles.push(toFile);
          return {
            jobId: 101,
            promise: new Promise((_res, rej) => {
              rejectFirst = rej;
            }),
          };
        })
        .mockImplementationOnce(({ toFile }: any) => {
          toFiles.push(toFile);
          return {
            jobId: 102,
            promise: new Promise(res => {
              resolveSecond = res;
            }),
          };
        });

      const firstPromise = store.downloadModel(qwen);
      await new Promise(resolve => setImmediate(resolve));
      expect(store.state).toBe('downloading');

      store.cancelDownload();
      expect(RNFS.stopDownload).toHaveBeenCalledWith(101);
      expect(store.state).toBe('idle');

      const secondPromise = store.downloadModel(qwen);
      await new Promise(resolve => setImmediate(resolve));
      expect(store.state).toBe('downloading');

      // Stale first download rejects after second download started
      rejectFirst(new Error('Aborted'));
      await firstPromise;

      // Stale download must not affect second download's state or temp file
      expect(store.state).toBe('downloading');
      expect(toFiles).toHaveLength(2);
      expect(toFiles[0]).not.toBe(toFiles[1]);
      expect(RNFS.unlink).not.toHaveBeenCalledWith(toFiles[1]);

      // Second download finishes cleanly
      resolveSecond({ statusCode: 200, bytesWritten: qwen.fileSizeBytes });
      await secondPromise;

      expect(RNFS.moveFile).toHaveBeenCalledWith(
        toFiles[1],
        expect.stringMatching(/qwen2\.5-1\.5b-instruct-q4_k_m\.gguf$/),
      );
      expect(store.state).toBe('idle');
    });
  });

  describe('loadModel and unloadModel', () => {
    it('rejects loading when state is not idle', async () => {
      await store.profileAndSelectBestModel();
      store.state = 'loading';

      await expect(store.loadModel()).rejects.toThrow(
        "Cannot load model in state 'loading'",
      );
    });

    it('rejects loading and skips initLlama when gateResult.allowed is false', async () => {
      await store.profileAndGate(getDefaultModel()); // Clef is blocked

      await expect(store.loadModel()).rejects.toThrow("architecture 'clef'");
      expect(initLlama).not.toHaveBeenCalled();
      expect(store.state).toBe('error');
    });

    it('rejects loading when model file is not present on disk', async () => {
      await store.profileAndSelectBestModel();
      (RNFS.exists as any).mockResolvedValue(false);

      await expect(store.loadModel()).rejects.toThrow('Model file not found');
      expect(store.state).toBe('error');
      expect(store.error).toContain('Model file not found');
    });

    it('initializes llama.rn context with progress callback and records runtimeBackend', async () => {
      await store.profileAndSelectBestModel();
      const active = store.activeModel!;
      (RNFS.exists as any).mockResolvedValue(true);

      const observedProgress: number[] = [];
      (initLlama as any).mockImplementationOnce(
        async (_params: any, onProgress?: (p: number) => void) => {
          if (onProgress) {
            onProgress(25);
            observedProgress.push(store.loadProgress);
            onProgress(70);
            observedProgress.push(store.loadProgress);
          }
          return mockContext;
        },
      );

      await store.loadModel();

      expect(initLlama).toHaveBeenCalledWith(
        {
          model: expect.stringMatching(/qwen2\.5-1\.5b-instruct-q4_k_m\.gguf$/),
          n_ctx: active.maxContextLength,
          n_gpu_layers: active.recommendedGpuLayers,
          use_mlock: true,
          use_mmap: true,
        },
        expect.any(Function),
      );

      expect(observedProgress).toEqual([25, 70]);
      expect(store.state).toBe('ready');
      expect(store.isReady).toBe(true);
      expect(store.loadProgress).toBe(100);
      expect(store.runtimeBackend).toEqual({
        androidLib: 'rnllama_jni_v8_2_dotprod_i8mm_opencl',
        gpu: true,
        gpuDevice: 'Qualcomm Adreno 740',
        reasonNoGPU: undefined,
      });
    });

    it('disables use_mlock on Android to preserve mmap demand-paging', async () => {
      Object.defineProperty(Platform, 'OS', { value: 'android', configurable: true });
      await store.profileAndSelectBestModel();
      (RNFS.exists as any).mockResolvedValue(true);

      await store.loadModel();

      expect(initLlama).toHaveBeenCalledWith(
        expect.objectContaining({
          use_mlock: false,
          use_mmap: true,
        }),
        expect.any(Function),
      );
    });

    it('passes stepped-down context and q8_0 KV cache when gateResult recommends it', async () => {
      (DeviceInfo.getTotalMemory as any).mockResolvedValueOnce(7.0 * 1024 * 1024 * 1024);
      const tightModel = {
        ...getModelById('qwen25-1.5b-q4km')!,
        fileSizeBytes: 5 * 1024 * 1024 * 1024,
        kvCacheMbPer1kTokens: 64,
      };
      await store.profileAndGate(tightModel);
      (RNFS.exists as any).mockResolvedValue(true);

      await store.loadModel();

      expect(initLlama).toHaveBeenCalledWith(
        expect.objectContaining({
          n_ctx: tightModel.recommendedContextLength,
          cache_type_k: 'q8_0',
          cache_type_v: 'q8_0',
        }),
        expect.any(Function),
      );
    });

    it('rejects loadModel when gateResult.allowed is false or missing', async () => {
      // Case 1: downloadModel sets activeModel without running profileAndGate
      await store.downloadModel();
      await expect(store.loadModel()).rejects.toThrow('Call profileAndGate() first');
      expect(initLlama).not.toHaveBeenCalled();

      // Case 2: profileAndSelectBestModel ran and denied the device
      store = new ModelStore();
      (DeviceInfo.getTotalMemory as any).mockResolvedValueOnce(2 * 1024 * 1024 * 1024);
      await store.profileAndSelectBestModel();

      await expect(store.loadModel()).rejects.toThrow('OOM crash');
      expect(initLlama).not.toHaveBeenCalled();
      expect(store.state).toBe('error');
    });

    it('releases native context cleanly on unloadModel and deduplicates concurrent unloads', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      await Promise.all([store.unloadModel(), store.unloadModel()]);

      expect(mockContext.release).toHaveBeenCalledTimes(1);
      expect(store.state).toBe('idle');
      expect(store.isReady).toBe(false);
      expect(store.runtimeBackend).toBeNull();
    });
  });

  describe('generate and stopGeneration', () => {
    it('rejects generation when no model is loaded', async () => {
      await expect(store.generate('Hello')).rejects.toThrow(
        'No model loaded. Call loadModel() first.',
      );
    });

    it('runs completion with streaming token callback and returns generation metrics', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      (mockContext.completion as any).mockImplementation(
        async (_opts: any, onToken: (data: { token: string }) => void) => {
          onToken({ token: 'Hello' });
          onToken({ token: ' world' });
          return {
            text: 'Hello world',
            tokens_predicted: 2,
            timings: {
              predicted_n: 2,
              predicted_per_second: 20.0,
            },
          };
        },
      );

      const result = await store.generate('Test prompt', 128, 0.7);

      expect(mockContext.completion).toHaveBeenCalledWith(
        expect.objectContaining({
          n_predict: 128,
          temperature: 0.7,
        }),
        expect.any(Function),
      );

      expect(result.text).toBe('Hello world');
      expect(result.tokensGenerated).toBe(2);
      expect(result.tokPerSec).toBe(20.0);
      expect(result.stopped).toBe(false);
      expect(store.state).toBe('ready');
      expect(store.lastResult).toEqual(result);
    });

    it('handles stopGeneration by aborting lease and invoking context.stopCompletion', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      let resolveCompletion: any;
      (mockContext.completion as any).mockImplementation(() => {
        return new Promise(resolve => {
          resolveCompletion = resolve;
        });
      });

      const genPromise = store.generate('Long prompt');
      expect(store.state).toBe('generating');

      const stopPromise = store.stopGeneration();
      let stopSettled = false;
      stopPromise.then(() => {
        stopSettled = true;
      });

      await new Promise(resolve => setImmediate(resolve));
      expect(mockContext.stopCompletion).toHaveBeenCalled();
      // stopGeneration must wait until generationPromise settles
      expect(stopSettled).toBe(false);

      // Resolve the stalled completion with interrupted flag
      resolveCompletion({
        text: 'Partial text',
        tokens_predicted: 1,
        interrupted: true,
      });

      await stopPromise;
      expect(stopSettled).toBe(true);

      const result = await genPromise;
      expect(result.stopped).toBe(true);
      expect(store.state).toBe('ready');

      // Immediate follow-up generation succeeds without state race
      (mockContext.completion as any).mockResolvedValueOnce({
        text: 'Next output',
        tokens_predicted: 2,
      });
      const next = await store.generate('Follow-up prompt');
      expect(next.text).toBe('Next output');
    });

    it('prevents use-after-free crash by safely stopping in-flight generation on unloadModel', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      let resolveCompletion: any;
      (mockContext.completion as any).mockImplementation(() => {
        return new Promise(resolve => {
          resolveCompletion = resolve;
        });
      });

      const genPromise = store.generate('In-flight prompt');
      expect(store.state).toBe('generating');

      // Delay context release to observe intermediate state
      let resolveRelease: any;
      (mockContext.release as any).mockImplementationOnce(() => {
        return new Promise(resolve => {
          resolveRelease = resolve;
        });
      });

      // Trigger unload while generation is still pending
      const unloadPromise = store.unloadModel();
      expect(store.state).toBe('unloading');

      expect(mockContext.stopCompletion).toHaveBeenCalled();

      // Simulate completion finishing after abort signal
      resolveCompletion({
        text: 'Aborted text',
        tokens_predicted: 1,
        interrupted: true,
      });

      await genPromise;

      // Store must remain 'unloading' rather than reverting to 'ready'
      expect(store.state).toBe('unloading');

      resolveRelease();
      await unloadPromise;

      expect(mockContext.release).toHaveBeenCalled();
      expect(store.state).toBe('idle');
    });
  });

  describe('dispose', () => {
    it('cancels active operations, unloads model, and resets all observable state', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      await store.dispose();

      expect(mockContext.release).toHaveBeenCalled();
      expect(store.state).toBe('idle');
      expect(store.activeModel).toBeNull();
      expect(store.deviceProfile).toBeNull();
      expect(store.gateResult).toBeNull();
      expect(store.lastResult).toBeNull();
      expect(store.streamingTokens).toBe('');
      expect(store.runtimeBackend).toBeNull();
    });

    it('stops generation on handleAppBackground and unloads context on handleMemoryWarning', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      let resolveCompletion: any;
      (mockContext.completion as any).mockImplementationOnce(
        () =>
          new Promise(resolve => {
            resolveCompletion = resolve;
          }),
      );

      const genPromise = store.generate('Background prompt');
      const bgPromise = store.handleAppBackground();
      await new Promise(resolve => setImmediate(resolve));
      expect(mockContext.stopCompletion).toHaveBeenCalled();

      resolveCompletion({ text: 'Partial', tokens_predicted: 1, interrupted: true });
      await bgPromise;
      await genPromise;
      expect(store.state).toBe('ready');

      await store.handleMemoryWarning();
      expect(mockContext.release).toHaveBeenCalledTimes(1);
      expect(store.state).toBe('idle');
    });

    it.each(['unloadModel', 'handleMemoryWarning'] as const)(
      'blocks new loads until the cancelled context is released after %s', async (action) => {
        await store.profileAndSelectBestModel();
        (RNFS.exists as any).mockResolvedValue(true);

        let resolveInit: any;
        (initLlama as any).mockImplementationOnce(
          () =>
            new Promise(resolve => {
              resolveInit = resolve;
            }),
        );

        const loadPromise = store.loadModel();
        await new Promise(resolve => setImmediate(resolve));
        expect(store.state).toBe('loading');

        // Both unmount and memory pressure must invalidate the pending load.
        await store[action]();
        expect(store.state).toBe('idle');

        await expect(store.loadModel()).rejects.toThrow('Previous model initialization is still pending.');
        expect(initLlama).toHaveBeenCalledTimes(1);

        let resolveRelease: () => void = () => {};
        mockContext.release.mockImplementationOnce(
          () => new Promise<void>(resolve => {
            resolveRelease = resolve;
          }),
        );
        resolveInit(mockContext);
        await new Promise(resolve => setImmediate(resolve));
        expect(mockContext.release).toHaveBeenCalledTimes(1);
        await expect(store.loadModel()).rejects.toThrow('Previous model initialization is still pending.');
        expect(initLlama).toHaveBeenCalledTimes(1);

        resolveRelease();
        await loadPromise;

        expect(mockContext.release).toHaveBeenCalledTimes(1);
        expect(store.state).toBe('idle');
        expect(store.isReady).toBe(false);

        await store.loadModel();
        expect(initLlama).toHaveBeenCalledTimes(2);
        expect(store.isReady).toBe(true);
      },
    );

    it('allows a new load after a cancelled initialization rejects', async () => {
      await store.profileAndSelectBestModel();
      let rejectInit: (error: Error) => void = () => {};
      (initLlama as any).mockImplementationOnce(
        () => new Promise((_, reject) => {
          rejectInit = reject;
        }),
      );

      const loadPromise = store.loadModel();
      await new Promise(resolve => setImmediate(resolve));
      await store.handleMemoryWarning();
      rejectInit(new Error('Native initialization failed'));
      await loadPromise;

      await store.loadModel();
      expect(initLlama).toHaveBeenCalledTimes(2);
      expect(store.isReady).toBe(true);
    });

    it('aborts generation before native completion if stopGeneration runs during chat formatting', async () => {
      let resolveFormat: any;
      (mockContext as any).getFormattedChat = jest.fn(
        () =>
          new Promise(resolve => {
            resolveFormat = resolve;
          }),
      );

      await store.profileAndSelectBestModel();
      await store.loadModel();

      try {
        const genPromise = store.generate('Prompt during formatting');
        await new Promise(resolve => setImmediate(resolve));

        const stopPromise = store.stopGeneration();
        resolveFormat({ type: 'llama-chat', prompt: 'Formatted prompt' });

        const [genResult] = await Promise.all([genPromise, stopPromise]);
        expect(mockContext.completion).not.toHaveBeenCalled();
        expect(genResult.stopped).toBe(true);
        expect(store.state).toBe('ready');
      } finally {
        delete (mockContext as any).getFormattedChat;
      }
    });

    it('cancels active benchmark signal before stopping generation on handleAppBackground', async () => {
      await store.profileAndSelectBestModel();
      await store.loadModel();

      const benchmarkSignal = store.startBenchmark();
      expect(benchmarkSignal.aborted).toBe(false);

      let resolveCompletion: any;
      (mockContext.completion as any).mockImplementationOnce(
        () =>
          new Promise(resolve => {
            resolveCompletion = resolve;
          }),
      );

      const genPromise = store.generate('Benchmark run');
      const bgPromise = store.handleAppBackground();
      expect(benchmarkSignal.aborted).toBe(true);

      resolveCompletion({ text: 'Stopped', tokens_predicted: 1, interrupted: true });
      await bgPromise;
      await genPromise;
      store.endBenchmark();
    });
  });
});
