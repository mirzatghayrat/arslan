/** The processor time this test's process has used, in ms. For a limit on work that waits for nothing: another program on a
 *  busy machine takes the clock's time, not this. */
export const cpuMs = (): number => {
  const { user, system } = process.cpuUsage();
  return (user + system) / 1000;
};
