# demucs_processor.py - Complete version

import os
import tempfile
import subprocess
import logging
import sys
from typing import List, Optional, Callable, Dict, Tuple
import numpy as np
import soundfile as sf
import shutil
from pathlib import Path
import threading
import json

logger = logging.getLogger(__name__)

class DemucsProcessor:
    """
    Enhanced Demucs processor that separates stems and keeps them in memory
    until the user explicitly requests to save the final mix or individual stems.
    
    Features:
    - Memory-based stem management
    - On-demand mixing and export
    - Real-time preview capabilities
    - Advanced progress tracking
    - Support for multiple output formats
    """
    
    def __init__(self, progress_callback: Optional[Callable] = None):
        """
        Initialize the Demucs processor.
        
        Args:
            progress_callback: Optional callback for progress updates (message, percentage)
        """
        self.progress_callback = progress_callback
        self.separated_stems = {}  # Dict of stem_name: {"path": file_path, "data": audio_data, "sr": sample_rate}
        self.temp_dir = None
        self.input_filename = None
        self.input_duration = None
        self.target_sample_rate = None
        self.is_processing = False
        self._processing_thread = None
        
        # Available models with descriptions
        self.available_models = {
            "htdemucs": "High-quality 4-stem separation (vocals, drums, bass, other)",
            "htdemucs_ft": "Fine-tuned version of htdemucs",
            "htdemucs_6s": "6-stem separation (vocals, drums, bass, guitar, piano, other)",
            "hdemucs_mmi": "Lighter model, faster processing",
            "mdx_extra": "Extra quality model",
            "mdx_extra_q": "Extra quality with quantization"
        }
    
    def check_dependencies(self) -> Dict[str, bool]:
        """
        Check if required dependencies are available.
        
        Returns:
            Dict mapping dependency names to availability status
        """
        dependencies = {
            'demucs': self._check_demucs(),
            'ffmpeg': self._check_ffmpeg(),
            'torch': self._check_torch(),
            'numpy': self._check_numpy(),
            'soundfile': self._check_soundfile()
        }
        
        # Check optional dependencies
        optional_deps = {
            'librosa': self._check_librosa(),
            'pygame': self._check_pygame(),
            'pydub': self._check_pydub()
        }
        
        dependencies.update(optional_deps)
        return dependencies
    
    def _check_demucs(self) -> bool:
        """Check if demucs is available."""
        try:
            result = subprocess.run([sys.executable, '-m', 'demucs.separate', '--help'], 
                                  capture_output=True, timeout=10)
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            try:
                import demucs
                return True
            except ImportError:
                return False
    
    def _check_ffmpeg(self) -> bool:
        """Check if ffmpeg is available."""
        try:
            result = subprocess.run(['ffmpeg', '-version'], 
                                  capture_output=True, timeout=5)
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False
    
    def _check_torch(self) -> bool:
        """Check if PyTorch is available."""
        try:
            import torch
            return True
        except ImportError:
            return False
    
    def _check_numpy(self) -> bool:
        """Check if numpy is available."""
        try:
            import numpy
            return True
        except ImportError:
            return False
    
    def _check_soundfile(self) -> bool:
        """Check if soundfile is available."""
        try:
            import soundfile
            return True
        except ImportError:
            return False
    
    def _check_librosa(self) -> bool:
        """Check if librosa is available for better resampling."""
        try:
            import librosa
            return True
        except ImportError:
            return False
    
    def _check_pygame(self) -> bool:
        """Check if pygame is available for audio playback."""
        try:
            import pygame
            return True
        except ImportError:
            return False
    
    def _check_pydub(self) -> bool:
        """Check if pydub is available for additional audio format support."""
        try:
            from pydub import AudioSegment
            return True
        except ImportError:
            return False
    
    def _update_progress(self, message: str, percentage: Optional[int] = None):
        """Update progress via callback."""
        if self.progress_callback:
            try:
                self.progress_callback(message, percentage)
            except Exception as e:
                logger.warning(f"Progress callback error: {e}")
        logger.info(f"Progress: {message}" + (f" ({percentage}%)" if percentage is not None else ""))
    
    def get_available_models(self) -> Dict[str, str]:
        """Get available Demucs models with descriptions."""
        return self.available_models.copy()
    
    def separate_stems_async(self, input_file: str, model: str = "htdemucs", 
                           completion_callback: Optional[Callable] = None) -> bool:
        """
        Start stem separation asynchronously.
        
        Args:
            input_file: Path to input audio file
            model: Demucs model to use
            completion_callback: Called when separation is complete (success: bool, stems: Dict)
            
        Returns:
            bool: True if separation started successfully
        """
        if self.is_processing:
            logger.warning("Already processing a file")
            return False
        
        def separation_worker():
            try:
                success = self.separate_stems(input_file, model)
                if completion_callback:
                    completion_callback(success, self.get_separated_stems() if success else {})
            except Exception as e:
                logger.error(f"Async separation error: {e}")
                if completion_callback:
                    completion_callback(False, {})
        
        self._processing_thread = threading.Thread(target=separation_worker)
        self._processing_thread.start()
        return True
    
    def separate_stems(self, input_file: str, model: str = "htdemucs") -> bool:
        """
        Separate audio file into stems using Demucs.
        Stems are stored in memory for mixing.
        
        Args:
            input_file: Path to input audio file
            model: Demucs model to use
            
        Returns:
            bool: True if separation was successful
        """
        try:
            self.is_processing = True
            self.input_filename = os.path.splitext(os.path.basename(input_file))[0]
            
            # Validate input file
            if not os.path.exists(input_file):
                raise FileNotFoundError(f"Input file not found: {input_file}")
            
            # Get input file info
            try:
                info = sf.info(input_file)
                self.input_duration = info.duration
                self.target_sample_rate = info.samplerate
                self._update_progress(f"Input file: {self.input_duration:.1f}s @ {self.target_sample_rate}Hz", 5)
            except Exception as e:
                logger.warning(f"Could not get input file info: {e}")
            
            # Create temporary directory for stems
            self.temp_dir = tempfile.mkdtemp(prefix="demucs_stems_")
            self._update_progress("Created temporary directory for processing", 10)
            
            # Prepare demucs command
            cmd = [
                sys.executable, '-m', 'demucs.separate',
                '--name', model,
                '--out', self.temp_dir,
                '--mp3',  # Output as MP3 for faster processing
                input_file
            ]
            
            self._update_progress(f"Starting separation with model {model}...", 15)
            
            # Run demucs separation with better progress monitoring
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=1,
                universal_newlines=True
            )
            
            # Monitor progress with better parsing
            base_progress = 15
            max_progress = 75
            
            while True:
                line = process.stdout.readline()
                if line == '' and process.poll() is not None:
                    break
                
                if line:
                    try:
                        line = line.strip()
                        
                        # Parse Demucs progress indicators
                        if '%' in line and '|' in line:
                            try:
                                # Extract percentage from progress bar
                                parts = line.split('%')
                                if len(parts) > 1:
                                    pct_str = parts[0].split()[-1]
                                    pct = int(pct_str)
                                    current_progress = base_progress + (pct * (max_progress - base_progress) // 100)
                                    self._update_progress(f"Processing: {pct}%", current_progress)
                            except (ValueError, IndexError):
                                pass
                        
                        # Log other meaningful output
                        if any(keyword in line.lower() for keyword in ['loading', 'separating', 'model']):
                            logger.debug(f"Demucs: {line}")
                        
                    except Exception as decode_error:
                        logger.debug(f"Could not parse output: {decode_error}")
            
            return_code = process.poll()
            
            if return_code == 0:
                self._update_progress("Demucs separation completed", 80)
                
                # Load separated stems into memory
                if self._load_separated_stems(model):
                    self._update_progress(f"Loaded {len(self.separated_stems)} stems into memory", 100)
                    return True
                else:
                    self._update_progress("Error: Could not load separated stems", 100)
                    return False
            else:
                self._update_progress(f"Demucs failed with return code {return_code}", 100)
                return False
                
        except Exception as e:
            self._update_progress(f"Error during separation: {str(e)}", 100)
            logger.error(f"Separation error: {e}")
            return False
        finally:
            self.is_processing = False
    
    def _load_separated_stems(self, model: str) -> bool:
        """
        Load separated stem files into memory and clean up temporary files.
        
        Args:
            model: Demucs model used for separation
            
        Returns:
            bool: True if stems were loaded successfully
        """
        if not self.temp_dir or not os.path.exists(self.temp_dir):
            return False
        
        try:
            # Find demucs output directory structure
            model_dir = os.path.join(self.temp_dir, model, self.input_filename)
            
            if not os.path.exists(model_dir):
                logger.error(f"Model output directory not found: {model_dir}")
                return False
            
            # Find stem files
            stem_files = [f for f in os.listdir(model_dir) 
                         if f.endswith(('.wav', '.mp3', '.flac'))]
            
            if not stem_files:
                logger.error("No stem files found in output directory")
                return False
            
            # Load each stem into memory
            self.separated_stems = {}
            loaded_count = 0
            
            for stem_file in stem_files:
                stem_name = os.path.splitext(stem_file)[0]
                file_path = os.path.join(model_dir, stem_file)
                
                try:
                    # Load audio data
                    audio_data, sample_rate = sf.read(file_path)
                    
                    # Ensure stereo
                    if len(audio_data.shape) == 1:
                        audio_data = np.column_stack([audio_data, audio_data])
                    
                    # Store stem information
                    self.separated_stems[stem_name] = {
                        'path': file_path,  # Keep path for reference
                        'data': audio_data.astype(np.float32),
                        'sample_rate': sample_rate,
                        'duration': len(audio_data) / sample_rate,
                        'channels': audio_data.shape[1] if len(audio_data.shape) > 1 else 1
                    }
                    
                    loaded_count += 1
                    logger.info(f"Loaded stem '{stem_name}': {audio_data.shape} @ {sample_rate}Hz")
                    
                    # Update target sample rate
                    if self.target_sample_rate is None:
                        self.target_sample_rate = sample_rate
                    else:
                        self.target_sample_rate = max(self.target_sample_rate, sample_rate)
                    
                except Exception as e:
                    logger.warning(f"Could not load stem {stem_name}: {e}")
            
            logger.info(f"Successfully loaded {loaded_count} stems: {list(self.separated_stems.keys())}")
            return loaded_count > 0
            
        except Exception as e:
            logger.error(f"Error loading stems: {e}")
            return False
    
    def get_separated_stems(self) -> Dict[str, Dict]:
        """
        Get information about separated stems.
        
        Returns:
            Dict mapping stem names to stem information (without raw audio data)
        """
        stem_info = {}
        for stem_name, stem_data in self.separated_stems.items():
            stem_info[stem_name] = {
                'duration': stem_data['duration'],
                'sample_rate': stem_data['sample_rate'],
                'channels': stem_data['channels'],
                'shape': stem_data['data'].shape
            }
        return stem_info
    
    def export_individual_stem(self, stem_name: str, output_path: str, 
                             volume: float = 1.0, output_format: str = 'wav') -> bool:
        """
        Export an individual stem to file.
        
        Args:
            stem_name: Name of stem to export
            output_path: Path for output file
            volume: Volume multiplier for the stem
            output_format: Output format ('wav', 'mp3', 'flac')
            
        Returns:
            bool: True if export successful
        """
        try:
            if stem_name not in self.separated_stems:
                logger.error(f"Stem '{stem_name}' not found")
                return False
            
            stem_info = self.separated_stems[stem_name]
            audio_data = stem_info['data'].copy() * volume
            sample_rate = stem_info['sample_rate']
            
            # Ensure output directory exists
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            
            # Handle different output formats
            if output_format.lower() == 'mp3':
                # For MP3, save as WAV first then convert
                temp_wav = output_path.rsplit('.', 1)[0] + '_temp.wav'
                sf.write(temp_wav, audio_data, sample_rate)
                
                # Convert to MP3 using FFmpeg
                cmd = ['ffmpeg', '-i', temp_wav, '-codec:a', 'libmp3lame', '-b:a', '320k', '-y', output_path]
                result = subprocess.run(cmd, capture_output=True)
                
                # Clean up temp file
                try:
                    os.remove(temp_wav)
                except:
                    pass
                
                if result.returncode != 0:
                    logger.error(f"MP3 conversion failed: {result.stderr.decode()}")
                    return False
            else:
                # Direct save for WAV/FLAC
                sf.write(output_path, audio_data, sample_rate)
            
            logger.info(f"Exported stem '{stem_name}' to: {output_path}")
            return True
            
        except Exception as e:
            logger.error(f"Error exporting stem '{stem_name}': {e}")
            return False
    
    def export_final_mix(self, output_path: str, stem_volumes: Dict[str, float], 
                        master_volume: float = 1.0, output_format: str = 'wav',
                        bitrate: int = 320) -> bool:
        """
        Export final mix with specified volumes to file.
        
        Args:
            output_path: Path for output file
            stem_volumes: Dict of stem_name -> volume (0.0 to 2.0)
            master_volume: Master volume multiplier
            output_format: Output format ('wav', 'mp3', 'flac')
            bitrate: Bitrate for lossy formats
            
        Returns:
            bool: True if export successful
        """
        try:
            if not self.separated_stems:
                logger.error("No separated stems available for export")
                return False
            
            self._update_progress("Preparing final mix...", 10)
            
            # Determine maximum duration and ensure consistent sample rate
            max_duration_samples = 0
            for stem_info in self.separated_stems.values():
                sample_rate = stem_info['sample_rate']
                if sample_rate == self.target_sample_rate:
                    max_duration_samples = max(max_duration_samples, len(stem_info['data']))
                else:
                    # Calculate equivalent length after resampling
                    resampled_length = int(len(stem_info['data']) * self.target_sample_rate / sample_rate)
                    max_duration_samples = max(max_duration_samples, resampled_length)
            
            # Initialize final mix buffer
            mixed_audio = np.zeros((max_duration_samples, 2), dtype=np.float32)
            
            # Mix stems
            stem_count = len([s for s, v in stem_volumes.items() if v > 0])
            processed_stems = 0
            
            for stem_name, stem_info in self.separated_stems.items():
                volume = stem_volumes.get(stem_name, 0.0)
                if volume <= 0:
                    continue
                
                audio_data = stem_info['data'].copy()
                sample_rate = stem_info['sample_rate']
                
                # Resample if necessary
                if sample_rate != self.target_sample_rate:
                    audio_data = self._resample_audio(audio_data, sample_rate, self.target_sample_rate)
                
                # Apply volume
                audio_data = audio_data * volume
                
                # Pad or truncate to match final length
                if len(audio_data) < max_duration_samples:
                    padded_audio = np.zeros((max_duration_samples, 2), dtype=np.float32)
                    padded_audio[:len(audio_data)] = audio_data
                    audio_data = padded_audio
                else:
                    audio_data = audio_data[:max_duration_samples]
                
                # Add to final mix
                mixed_audio += audio_data
                
                processed_stems += 1
                progress = 10 + int(70 * processed_stems / stem_count)
                self._update_progress(f"Mixed stem: {stem_name}", progress)
            
            # Apply master volume
            mixed_audio *= master_volume
            
            # Normalize to prevent clipping
            max_value = np.max(np.abs(mixed_audio))
            if max_value > 1.0:
                mixed_audio = mixed_audio / max_value
                self._update_progress("Applied normalization to prevent clipping", 85)
            
            self._update_progress("Saving final mix...", 90)
            
            # Ensure output directory exists
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            
            # Save with format-specific settings
            if output_format.lower() == 'mp3':
                # For MP3, use temporary WAV then convert with FFmpeg
                temp_wav = output_path.rsplit('.', 1)[0] + '_temp.wav'
                sf.write(temp_wav, mixed_audio, self.target_sample_rate)
                
                # Convert to MP3
                mp3_cmd = [
                    'ffmpeg', '-i', temp_wav,
                    '-codec:a', 'libmp3lame',
                    '-b:a', f'{bitrate}k',
                    '-y', output_path
                ]
                
                result = subprocess.run(mp3_cmd, capture_output=True)
                os.remove(temp_wav)  # Clean up temp file
                
                if result.returncode != 0:
                    raise Exception(f"MP3 encoding failed: {result.stderr.decode()}")
            else:
                # Direct save for WAV/FLAC
                sf.write(output_path, mixed_audio, self.target_sample_rate)
            
            self._update_progress(f"Final mix saved to: {output_path}", 100)
            logger.info(f"Successfully exported final mix to: {output_path}")
            return True
            
        except Exception as e:
            self._update_progress(f"Error exporting final mix: {str(e)}", 100)
            logger.error(f"Export error: {e}")
            return False
    
    def _resample_audio(self, audio_data: np.ndarray, from_sr: int, to_sr: int) -> np.ndarray:
        """
        Resample audio data from one sample rate to another.
        
        Args:
            audio_data: Input audio data
            from_sr: Source sample rate
            to_sr: Target sample rate
            
        Returns:
            np.ndarray: Resampled audio data
        """
        if from_sr == to_sr:
            return audio_data
        
        try:
            # Try using librosa if available for better quality resampling
            import librosa
            if len(audio_data.shape) == 1:
                # Mono audio
                resampled = librosa.resample(audio_data, orig_sr=from_sr, target_sr=to_sr)
            else:
                # Stereo audio - resample each channel separately
                resampled_channels = []
                for channel in range(audio_data.shape[1]):
                    resampled_channel = librosa.resample(
                        audio_data[:, channel], orig_sr=from_sr, target_sr=to_sr
                    )
                    resampled_channels.append(resampled_channel)
                resampled = np.column_stack(resampled_channels)
            
            logger.info(f"Resampled audio from {from_sr}Hz to {to_sr}Hz using librosa")
            return resampled.astype(np.float32)
            
        except ImportError:
            # Fallback to simple linear interpolation
            ratio = to_sr / from_sr
            new_length = int(len(audio_data) * ratio)
            
            if len(audio_data.shape) == 1:
                # Mono audio
                indices = np.linspace(0, len(audio_data) - 1, new_length)
                resampled = np.interp(indices, np.arange(len(audio_data)), audio_data)
            else:
                # Stereo audio
                indices = np.linspace(0, len(audio_data) - 1, new_length)
                resampled_channels = []
                for channel in range(audio_data.shape[1]):
                    resampled_channel = np.interp(
                        indices, np.arange(len(audio_data)), audio_data[:, channel]
                    )
                    resampled_channels.append(resampled_channel)
                resampled = np.column_stack(resampled_channels)
            
            logger.warning(f"Resampled audio from {from_sr}Hz to {to_sr}Hz using basic interpolation")
            return resampled.astype(np.float32)
        
        except Exception as e:
            logger.error(f"Resampling failed: {e}")
            # Return original data as fallback
            return audio_data
    
    def cleanup_temp_files(self):
        """Clean up temporary files and directories."""
        if self.temp_dir and os.path.exists(self.temp_dir):
            try:
                shutil.rmtree(self.temp_dir)
                logger.info(f"Cleaned up temporary directory: {self.temp_dir}")
                self.temp_dir = None
            except Exception as e:
                logger.warning(f"Could not clean up temp directory {self.temp_dir}: {e}")
    
    def get_stem_preview_data(self, stem_name: str, start_time: float = 0.0, 
                             duration: float = 30.0) -> Optional[Tuple[np.ndarray, int]]:
        """
        Get a preview section of a stem for real-time playback.
        
        Args:
            stem_name: Name of stem to preview
            start_time: Start time in seconds
            duration: Duration in seconds
            
        Returns:
            Tuple of (audio_data, sample_rate) or None if stem not found
        """
        if stem_name not in self.separated_stems:
            return None
        
        stem_info = self.separated_stems[stem_name]
        audio_data = stem_info['data']
        sample_rate = stem_info['sample_rate']
        
        # Calculate sample indices
        start_sample = int(start_time * sample_rate)
        end_sample = int((start_time + duration) * sample_rate)
        
        # Ensure we don't exceed audio bounds
        start_sample = max(0, min(start_sample, len(audio_data)))
        end_sample = max(start_sample, min(end_sample, len(audio_data)))
        
        preview_data = audio_data[start_sample:end_sample].copy()
        
        return preview_data, sample_rate
    
    def create_preview_mix(self, stem_volumes: Dict[str, float], 
                          master_volume: float = 1.0,
                          start_time: float = 0.0, 
                          duration: float = 30.0) -> Optional[Tuple[np.ndarray, int]]:
        """
        Create a preview mix of selected stems with specified volumes.
        
        Args:
            stem_volumes: Dict of stem_name -> volume (0.0 to 2.0)
            master_volume: Master volume multiplier
            start_time: Start time for preview in seconds
            duration: Preview duration in seconds
            
        Returns:
            Tuple of (mixed_audio_data, sample_rate) or None if no stems available
        """
        if not self.separated_stems:
            return None
        
        # Get the maximum length needed for the preview
        target_sr = self.target_sample_rate or 44100
        preview_samples = int(duration * target_sr)
        mixed_audio = np.zeros((preview_samples, 2), dtype=np.float32)
        
        active_stems = 0
        
        for stem_name, volume in stem_volumes.items():
            if volume <= 0 or stem_name not in self.separated_stems:
                continue
            
            stem_info = self.separated_stems[stem_name]
            stem_sr = stem_info['sample_rate']
            
            # Get start sample for this stem
            start_sample = int(start_time * stem_sr)
            end_sample = int((start_time + duration) * stem_sr)
            
            # Extract preview section
            if start_sample < len(stem_info['data']):
                end_sample = min(end_sample, len(stem_info['data']))
                stem_preview = stem_info['data'][start_sample:end_sample].copy()
                
                # Resample if necessary
                if stem_sr != target_sr:
                    stem_preview = self._resample_audio(stem_preview, stem_sr, target_sr)
                
                # Apply volume
                stem_preview *= volume
                
                # Ensure correct length
                if len(stem_preview) > preview_samples:
                    stem_preview = stem_preview[:preview_samples]
                elif len(stem_preview) < preview_samples:
                    padded = np.zeros((preview_samples, 2), dtype=np.float32)
                    padded[:len(stem_preview)] = stem_preview
                    stem_preview = padded
                
                # Add to mix
                mixed_audio += stem_preview
                active_stems += 1
        
        if active_stems == 0:
            return None
        
        # Apply master volume
        mixed_audio *= master_volume
        
        # Prevent clipping
        max_value = np.max(np.abs(mixed_audio))
        if max_value > 1.0:
            mixed_audio = mixed_audio / max_value
        
        return mixed_audio, target_sr
    
    def get_processing_status(self) -> Dict[str, any]:
        """
        Get current processing status.
        
        Returns:
            Dict with processing information
        """
        return {
            'is_processing': self.is_processing,
            'input_filename': self.input_filename,
            'input_duration': self.input_duration,
            'stems_count': len(self.separated_stems),
            'stems_available': list(self.separated_stems.keys()),
            'target_sample_rate': self.target_sample_rate
        }
    
    def __del__(self):
        """Cleanup on object destruction."""
        self.cleanup_temp_files()