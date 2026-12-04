import { useEffect, useRef } from 'react';
import * as echarts from 'echarts';

interface Props {
  option: Record<string, unknown>;
}

export default function EChart({ option }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!containerRef.current) return;

    const chart = echarts.init(containerRef.current);
    chart.setOption(option as echarts.EChartsOption);

    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(containerRef.current);

    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [option]);

  return <div className="chart" ref={containerRef} />;
}
