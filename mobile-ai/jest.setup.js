/* eslint-env jest */
jest.mock('react-native-device-info', () =>
  require('react-native-device-info/jest/react-native-device-info-mock'),
);

jest.mock('react-native-fs', () => ({
  DocumentDirectoryPath: '/mock/documents',
  exists: jest.fn().mockResolvedValue(true),
  stat: jest.fn().mockResolvedValue({size: 6_040_541_344}),
  hash: jest
    .fn()
    .mockResolvedValue('cf747351878a0e569fd9d6681395bd723e111f63a4f6fe6e26e7563dfdfa9b0a'),
  mkdir: jest.fn().mockResolvedValue(undefined),
  downloadFile: jest.fn().mockReturnValue({
    jobId: 1,
    promise: Promise.resolve({statusCode: 200, bytesWritten: 6_040_541_344}),
  }),
  stopDownload: jest.fn(),
  moveFile: jest.fn().mockResolvedValue(undefined),
  unlink: jest.fn().mockResolvedValue(undefined),
}));

jest.mock('@pocketpalai/llama.rn', () => ({
  initLlama: jest.fn(),
  getBackendDevicesInfo: jest.fn().mockResolvedValue([]),
}));
