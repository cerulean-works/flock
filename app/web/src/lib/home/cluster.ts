/** What Home shows of the Slurm clusters: GPUs held by running jobs, and the queue behind them. */
export interface ClusterGlance {
	/** Canopy's Slurm page, as people open it. */
	href: string;
	/** GPUs allocated now, across the tracked GPU classes. */
	allocated: number;
	/** Their total, when Canopy knows it. */
	capacity: number | null;
	/** Allocated GPUs over Canopy's window (2 hours), oldest first. */
	points: { x: number; y: number | null }[];
	running: number;
	pending: number;
}
